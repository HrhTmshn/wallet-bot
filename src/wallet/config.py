from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Config(BaseSettings):
    model_config = SettingsConfigDict(
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    telegram_bot_token: str = Field(min_length=10)
    telegram_admin_id: int
    groq_api_key: str = Field(min_length=10)
    google_ai_studio_api_key: str = Field(min_length=10)

    tz: str = "Europe/Kyiv"
    currency: str = "UAH"


def load_config(env_path: Path) -> Config:
    if not env_path.exists():
        raise FileNotFoundError(
            f".env not found at {env_path}. "
            "Copy .env.example to .env and fill in real values."
        )
    return Config(_env_file=str(env_path), _env_file_encoding="utf-8")
