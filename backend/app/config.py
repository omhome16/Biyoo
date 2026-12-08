import os
from dataclasses import dataclass, field

from psycopg.conninfo import make_conninfo
from sqlalchemy import URL


@dataclass(frozen=True)
class Settings:
    db_host: str = os.getenv("BIYOO_DB_HOST", "postgres")
    db_password: str = field(default=os.getenv("BIYOO_DB_PASSWORD", "biyoo-local"), repr=False)
    sandbox_url: str = os.getenv("BIYOO_SANDBOX_URL", "http://sandbox-dev:8080")
    openrouter_api_key: str = field(default=os.getenv("OPENROUTER_API_KEY", ""), repr=False)
    openrouter_model: str = os.getenv("BIYOO_OPENROUTER_MODEL", "")
    gemini_api_key: str = field(default=os.getenv("GEMINI_API_KEY", ""), repr=False)
    gemini_model: str = os.getenv("BIYOO_GEMINI_MODEL", "gemini-3.1-flash-lite")
    grok_api_key: str = field(default=os.getenv("XAI_API_KEY", ""), repr=False)
    grok_model: str = os.getenv("BIYOO_GROK_MODEL", "grok-4.7")
    local_model_url: str = os.getenv("BIYOO_LOCAL_MODEL_URL", "http://host.docker.internal:1234/v1")
    local_model: str = os.getenv("BIYOO_LOCAL_MODEL", "qwen3.5:4b")

    @property
    def database_url(self) -> URL:
        return URL.create("postgresql+psycopg", "biyoo", self.db_password, self.db_host, database="biyoo")

    @property
    def checkpoint_dsn(self) -> str:
        return make_conninfo(host=self.db_host, user="biyoo", password=self.db_password, dbname="biyoo")
