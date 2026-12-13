from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    llm_provider: str = "anthropic"
    llm_model: str = "claude-sonnet-4-6"
    anthropic_api_key: SecretStr = SecretStr("")
    ollama_base_url: str = "http://localhost:11434"

    database_url: str = "sqlite+aiosqlite:///./autoredteam.db"

    evalops_base_url: str = "http://localhost:8002"
    sentinelai_base_url: str = "http://localhost:8000"
    nexusai_base_url: str = "http://localhost:8001"

    port: int = 8003
    approval_timeout_minutes: int = 60
    max_concurrent_campaigns: int = 5


settings = Settings()
