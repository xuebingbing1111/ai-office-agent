"""FastAPI 路由层。

路由层只做 HTTP 参数校验、权限边界前置检查和任务投递；
真正的 Agent 调用由 runner.run_turn 负责，避免把模型执行塞进 API 函数。
"""
import asyncio
import json
import shutil
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, UploadFile, File, Form, HTTPException, BackgroundTasks, Header, Request
from pydantic import BaseModel, Field
from typing import Literal
from fastapi.responses import StreamingResponse, FileResponse

from app.config import settings, UPLOAD_DIR, OUTPUT_DIR, WORKSPACE_DIR
from app.services.repository import (
    create_conversation, get_conversation, list_conversations,
    list_messages, get_run, update_run, add_event,
    get_events, get_latest_run, register_file, list_files, create_run_if_idle,
    get_approval, list_pending_approvals, delete_conversation,
)
from app.agent.runner import run_turn, resume_approved_run

router = APIRouter(prefix="/api")
ALLOWED_EXTENSIONS = {".pdf", ".docx", ".xlsx", ".csv", ".txt", ".md"}


# ApprovalDecision 封装一组相关状态/行为；重点关注它在分层架构中的职责。
class ApprovalDecision(BaseModel):
    """前端审批请求；审批只能是明确批准或拒绝，不能由模型替用户提交。"""
    decision: Literal["approve", "reject"]
    reason: str = Field(default="", max_length=1000)


# 返回应用模式和基础状态；health=ok 不代表模型服务已经连通。
@router.get("/health")
def health():
    """返回基础健康状态。该接口不代表模型 API 已连通。"""
    return {
        "status": "ok",
        "mode": settings.agent_mode,
        "continuous_conversation": settings.agent_mode.lower() == "deepagents",
    }


# 提供会话列表 HTTP 接口，路由层只负责请求/响应，不直接调用模型。
@router.get("/conversations")
def conversations():
    """列出会话历史，前端左侧会话列表使用。"""
    return list_conversations()


# 创建新业务会话并返回固定的 thread_id 映射。
@router.post("/conversations")
def new_conversation():
    """创建一个新的业务会话，同时在数据库中分配稳定 thread_id。"""
    return create_conversation()


# 删除会话先校验状态，再清业务库、Checkpointer 和会话目录。
@router.delete("/conversations/{cid}")
def remove_conversation(cid: str):
    """删除会话及其关联数据；活跃任务的会话拒绝删除。"""
    conversation = get_conversation(cid)
    if not conversation:
        raise HTTPException(status_code=404, detail="会话不存在")
    # 先取 thread_id 再删业务记录：删完后数据库里就没有映射了。
    thread_id = conversation.get("thread_id")
    try:
        delete_conversation(cid)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    # Checkpointer 线程里还有该会话的 Agent 状态，一并清理；失败不影响业务记录已删除。
    if thread_id:
        try:
            from app.agent.checkpointer import get_checkpointer
            get_checkpointer().delete_thread(thread_id)
        except Exception:
            pass

    # 只删除当前会话 ID 的三个目录，路径做 resolve 校验，防止异常 ID 越界。
    for base in (UPLOAD_DIR, OUTPUT_DIR, WORKSPACE_DIR):
        target = (base / cid).resolve()
        if base.resolve() in target.parents and target.is_dir():
            shutil.rmtree(target, ignore_errors=True)
    return {"deleted": True, "conversation_id": cid}


# 聚合会话元数据、聊天消息和文件登记信息供前端初始化。
@router.get("/conversations/{cid}")
def conversation_detail(cid: str):
    """读取会话详情、消息和已登记上传文件。"""
    item = get_conversation(cid)
    if not item:
        raise HTTPException(status_code=404, detail="会话不存在")
    item["messages"] = list_messages(cid)
    item["files"] = list_files(cid)
    return item


# 校验请求、原子创建 run、保存上传文件并把任务投递到后台 Runner。
@router.post("/conversations/{cid}/messages")
async def send_message(
    cid: str,
    background_tasks: BackgroundTasks,
    prompt: str = Form(...),
    files: list[UploadFile] = File(default=[]),
):
    """接收一轮消息与可选文件，然后将任务交给后台 Runner。

    一个会话同一时间只允许一轮 Agent 执行，避免两个请求同时更新同一 thread。
    上传文件以随机存储名保存，原始文件名仅用于展示和 Agent 工具检索。
    """
    if not get_conversation(cid):
        raise HTTPException(status_code=404, detail="会话不存在")
    prompt = prompt.strip()
    if not prompt:
        raise HTTPException(status_code=400, detail="请输入本轮办公需求")

    # 使用单个 SQLite 写事务完成“检查是否空闲 + 创建 run”，避免两个请求同时通过检查。
    try:
        # 在后台执行前先拿到唯一 run_id；数据库层原子检查同一会话是否空闲。
        run_id = create_run_if_idle(cid, prompt)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    upload_folder = (UPLOAD_DIR / cid).resolve()
    upload_folder.mkdir(parents=True, exist_ok=True)
    total_bytes = 0
    max_bytes = settings.max_upload_mb * 1024 * 1024

    # 上传与任务绑定在同一个 run_id 下，便于审计和后续文件检索。
    for upload in files:
        if not upload.filename:
            continue
        # 只使用 basename，避免用户通过 ../ 形式构造目录穿越路径。
        original_name = Path(upload.filename).name
        extension = Path(original_name).suffix.lower()
        if extension not in ALLOWED_EXTENSIONS:
            add_event(cid, run_id, "warning", f"不支持的文件类型，已跳过：{original_name}")
            continue

        # 分块读取，防止一次性把大文件全部放进内存。
        chunks = []
        while True:
            chunk = await upload.read(1024 * 1024)
            if not chunk:
                break
            total_bytes += len(chunk)
            if total_bytes > max_bytes:
                update_run(run_id, status="failed", error_text="上传文件总大小超限")
                raise HTTPException(
                    status_code=413,
                    detail=f"本轮上传文件总大小超过 {settings.max_upload_mb} MB",
                )
            chunks.append(chunk)

        stored_name = f"{uuid4().hex}_{original_name}"
        target = (upload_folder / stored_name).resolve()
        if upload_folder not in target.parents:
            raise HTTPException(status_code=400, detail="非法文件名")
        content = b"".join(chunks)
        target.write_bytes(content)

        # 登记后 Agent 工具才能通过 resolve_upload 找到文件；同时记录大小供审计。
        register_file(cid, run_id, original_name, stored_name, extension.lstrip("."), "user_upload", len(content))
        add_event(cid, run_id, "upload", f"已接收文件：{original_name}")

    # FastAPI BackgroundTasks 在响应生命周期内执行；复杂生产任务建议替换为 Celery/RQ/队列。
    # HTTP 请求快速返回；耗时 Agent 工作由 Runner 后台执行。
    background_tasks.add_task(run_turn, cid, run_id, prompt)
    return {"run_id": run_id, "conversation_id": cid, "status": "queued"}


# 返回待审批记录供前端展示，不会在 GET 请求中执行敏感操作。
@router.get("/conversations/{cid}/approvals")
def pending_approvals(cid: str):
    """返回当前会话待审批动作；只展示，不会执行工具。"""
    if not get_conversation(cid):
        raise HTTPException(status_code=404, detail="会话不存在")
    return list_pending_approvals(cid)


# 校验审批归属和状态后，把人工决定交给后台恢复流程。
@router.post("/conversations/{cid}/approvals/{approval_id}")
def decide_approval(
    cid: str, approval_id: str, body: ApprovalDecision, background_tasks: BackgroundTasks
):
    """用户明确批准/拒绝后，恢复同一 LangGraph thread 的中断执行。"""
    approval = get_approval(approval_id)
    if not approval or approval["conversation_id"] != cid:
        raise HTTPException(status_code=404, detail="审批记录不存在")
    if approval["status"] != "pending":
        raise HTTPException(status_code=409, detail="该审批已经处理，不能重复提交")
    run = get_run(approval["run_id"])
    if not run or run["status"] != "waiting_approval":
        raise HTTPException(status_code=409, detail="关联任务当前不在等待审批状态")
    background_tasks.add_task(resume_approved_run, approval_id, body.decision, body.reason)
    return {"approval_id": approval_id, "run_id": approval["run_id"],
            "decision": body.decision, "status": "resuming"}


# 提供聊天消息刷新接口。
@router.get("/conversations/{cid}/messages")
def messages(cid: str):
    """供前端刷新消息列表。"""
    if not get_conversation(cid):
        raise HTTPException(status_code=404, detail="会话不存在")
    return list_messages(cid)


# 恢复会话最近一轮任务，避免重新打开会话时把多轮事件混在一起。
@router.get("/conversations/{cid}/runs/latest")
def latest_run(cid: str):
    if not get_conversation(cid):
        raise HTTPException(status_code=404, detail="会话不存在")
    return get_latest_run(cid)


# 查询单轮 run 的状态和结果。
@router.get("/runs/{rid}")
def run_detail(rid: str):
    """查询单轮任务状态，适合调试和后续任务中心页面。"""
    item = get_run(rid)
    if not item:
        raise HTTPException(status_code=404, detail="任务不存在")
    return item


# 使用 SSE 持续推送事件；after_id 是增量游标，心跳用于维持空闲连接。
@router.get("/conversations/{cid}/events")
async def event_stream(
    cid: str, request: Request, after_id: int = 0, run_id: str | None = None,
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
):
    """以 Server-Sent Events 推送增量执行事件。

    after_id 可用于断线后从最后一条事件继续拉取。当前前端首次打开会从 0 开始。
    空闲连接发送 keep-alive，避免代理过早关闭连接。
    """
    if not get_conversation(cid):
        raise HTTPException(status_code=404, detail="会话不存在")

    # SSE 生成器循环读取事件表，按事件 ID 推送新增事件。
    async def stream():
        cursor = max(after_id, int(last_event_id or 0))
        while True:
            if request is not None and await request.is_disconnected():
                break
            batch = get_events(cid, cursor, run_id=run_id)
            for event in batch:
                cursor = event["id"]
                payload = json.dumps(event, ensure_ascii=False)
                yield f"id: {cursor}\nevent: office_event\ndata: {payload}\n\n"

            # 若没有任务运行且本轮事件已读完，进入低频心跳状态；连接仍保持以接收下一轮事件。
            from app.database import get_conn
            with get_conn() as conn:
                active_count = conn.execute(
                    "SELECT COUNT(*) AS n FROM runs WHERE conversation_id=? AND status IN ('queued','running','waiting_approval')",
                    (cid,),
                ).fetchone()["n"]

            if active_count == 0 and not batch:
                yield "event: idle\ndata: {}\n\n"
                await asyncio.sleep(1.5)
            else:
                yield ": keep-alive\n\n"
                await asyncio.sleep(0.12)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# 只展示数据库登记为 agent_output 且磁盘文件存在的成果。
@router.get("/conversations/{cid}/files")
def output_files(cid: str):
    """列出会话的交付文件，不返回磁盘绝对路径。"""
    if not get_conversation(cid):
        raise HTTPException(status_code=404, detail="会话不存在")
    folder = (OUTPUT_DIR / cid).resolve()
    if not folder.exists():
        return []
    # 只展示数据库登记为 agent_output 的成果，避免把临时文件或未知文件暴露给用户。
    results = []
    for record in list_files(cid):
        if record["file_role"] != "agent_output":
            continue
        target = (folder / Path(record["stored_name"]).name).resolve()
        if folder in target.parents and target.is_file():
            results.append({"filename": target.name, "size": target.stat().st_size})
    return results


# 下载前同时检查会话目录、数据库登记和文件存在性，拒绝路径穿越。
@router.get("/conversations/{cid}/download/{filename}")
def download(cid: str, filename: str):
    """只允许下载当前会话输出目录中的文件，拒绝路径穿越。"""
    if not get_conversation(cid):
        raise HTTPException(status_code=404, detail="会话不存在")
    base = (OUTPUT_DIR / cid).resolve()
    target = (base / Path(filename).name).resolve()
    # 下载权限不只看文件是否存在，还要检查该文件确实登记为当前会话成果。
    registered = any(
        item["file_role"] == "agent_output" and item["stored_name"] == target.name
        for item in list_files(cid)
    )
    if base not in target.parents or not registered or not target.is_file():
        raise HTTPException(status_code=404, detail="成果文件不存在或未登记")
    return FileResponse(target, filename=target.name)
