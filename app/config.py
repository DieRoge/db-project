from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    db_host: str = "127.0.0.1"
    db_port: int = 5432
    db_name: str = "parter"
    db_user: str = "parter_app"
    db_password: SecretStr


@lru_cache
def settings() -> Settings:
    return Settings()
