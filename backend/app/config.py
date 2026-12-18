"""全局配置与目录初始化。

本模块只负责读取环境变量、定义受控的数据目录，不负责业务逻辑。
Agent 能访问的工作区被限制在 storage/workspaces/<conversation_id>，
不能把项目根目录或 .env 所在目录交给 Agent。
"""
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[1]
STORAGE_DIR = BACKEND_DIR / "storage"
UPLOAD_DIR = STORAGE_DIR / "uploads"
OUTPUT_DIR = STORAGE_DIR / "outputs"
WORKSPACE_DIR = STORAGE_DIR / "workspaces"
SKILLS_SOURCE_DIR = BACKEND_DIR / "skills"
DB_PATH = STORAGE_DIR / "office_agent.sqlite3"
CHECKPOINT_PATH = STORAGE_DIR / "agent_checkpoints.sqlite"
LONG_TERM_MEMORY_PATH = STORAGE_DIR / "long_term_memory.sqlite"

for path in (STORAGE_DIR, UPLOAD_DIR, OUTPUT_DIR, WORKSPACE_DIR):
    path.mkdir(parents=True, exist_ok=True)


# Settings 封装一组相关状态/行为；重点关注它在分层架构中的职责。
class Settings(BaseSettings):
    app_name: str = "智办公 AI Office Agent 2.3.1"
    agent_mode: str = "demo"  # demo 只验证链路，不会调用大模型
    frontend_origin: str = "http://localhost:5173"
    deepseek_api_key: str = ""
    deepseek_model: str = "deepseek-chat"
    deepseek_base_url: str = "https://api.deepseek.com"
    tavily_api_key: str = ""
    max_upload_mb: int = 20
    # 当前版本无登录系统，因此使用单用户本地命名空间；生产环境必须改为认证用户/租户 ID。
    memory_scope_id: str = "local_user"
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore", case_sensitive=False)


settings = Settings()
