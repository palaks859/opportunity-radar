from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+asyncpg://radar:radar_pass@127.0.0.1:5433/opportunity_radar"
    sync_database_url: str = "postgresql+psycopg://radar:radar_pass@127.0.0.1:5433/opportunity_radar"
    redis_url: str = "redis://127.0.0.1:6379/0"

    ollama_base_url: str = "http://127.0.0.1:11434"
    extraction_model: str = "ollama/llama3.2"
    matching_model: str = "anthropic/claude-3-5-sonnet-latest"
    daily_budget_usd: float = 0.25


settings = Settings()