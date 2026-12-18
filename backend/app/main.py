"""FastAPI 应用入口。"""
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.config import settings
from app.database import init_db
from app.api.routes import router

app = FastAPI(
    title=settings.app_name,
    version="2.2.0",
    description="基于 Deep Agents 的连续对话式办公智能体项目",
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.frontend_origin, "http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(router)


# FastAPI 启动时初始化业务数据库 schema。
@app.on_event("startup")
def startup():
    """启动时执行业务 SQLite schema 初始化和向前兼容迁移。"""
    init_db()
