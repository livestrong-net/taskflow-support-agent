from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # LLM
    mesh_api_key: str = ""
    mesh_api_base_url: str = "https://api.meshapi.ai/v1"
    llm_model: str = "anthropic/claude-3.7-sonnet"

    # Agent
    max_tool_calls_per_turn: int = 5
    conversation_buffer_size: int = 20

    # Storage
    db_path: str = "storage/taskflow.db"
    session_dir: str = "sessions"
    session_ttl_hours: int = 24

    # Observability
    log_level: str = "INFO"

    model_config = {"env_file": ".env", "env_file_encoding": "utf-8"}


settings = Settings()
