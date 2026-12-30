from datetime import date
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="MILLGRAPH_")

    database_url: str = "postgresql://millgraph:practice-only@localhost:5344/millgraph"
    graph_url: str = "http://localhost:9303"
    tools_url: str = "http://localhost:9302/mcp"
    partner_url: str = "http://localhost:9301"
    secret: str = "practice-only-change-me-for-anything-real"
    partner_key: str = "practice-only-partner-key"
    data: Path = Path(__file__).resolve().parents[2] / "data"

    # Empty: fixed rules play every agent, offline and free. For a real model: ollama:gpt-oss:20b, or
    # anthropic:claude-opus-5-6
    model: str = ""
    case_tokens: int = 200_000  # a case that needs more than this goes to a person

    # The factory's data is from one invented week, so the desk's today is fixed too.
    today: date = date(2027, 1, 11)


settings = Settings()
