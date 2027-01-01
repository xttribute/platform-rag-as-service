from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    rag_port: int = 8900
    database_url: str = "postgresql://rag:rag@localhost:5439/rag"
    rag_bootstrap_tenants: str = ""
    rag_admin_key: str = "key-rag-admin"
    identity_api_url: str = "http://localhost:4100"
    rag_console_tenant_id: str = "xttribute"
    embedding_model: str = "text-embedding-3-small"
    embedding_dim: int = 384
    openai_api_key: str = ""
    generation_model: str = "gpt-4o-mini"
    object_store: str = "local"
    object_store_dir: str = "./data/objects"
    gcs_bucket: str = ""
    rag_worker_inline: bool = True
    rag_migrate_on_start: bool = True
    max_inline_text_bytes: int = 1_000_000
    max_upload_bytes: int = 20_000_000
    extractor_timeout_seconds: float = 120.0
    rag_cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000,http://localhost:3001,http://127.0.0.1:3001"


settings = Settings()
