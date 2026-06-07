from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from wallet.infra.secrets import decrypt, parse_env_text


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
    encrypted_path = env_path.with_suffix(env_path.suffix + ".dpapi")
    if encrypted_path.exists():
        ciphertext = encrypted_path.read_bytes()
        try:
            plaintext = decrypt(ciphertext).decode("utf-8")
        except Exception as e:
            raise RuntimeError(
                f"Failed to decrypt {encrypted_path.name}: {e}. "
                "Either re-run `wallet.exe --encrypt-env` on this machine/user, "
                "or remove the .dpapi file to fall back to plaintext .env."
            ) from e
        return _config_from_dict(parse_env_text(plaintext))

    if not env_path.exists():
        raise FileNotFoundError(
            f"Neither {encrypted_path.name} nor {env_path.name} found next to the executable. "
            f"Copy .env.example to .env and fill in real values, "
            f"then optionally run `wallet.exe --encrypt-env` to protect it."
        )
    return Config(_env_file=str(env_path), _env_file_encoding="utf-8")


def _config_from_dict(values: dict[str, str]) -> Config:
    lower = {k.lower(): v for k, v in values.items()}
    return Config(**lower)  # type: ignore[arg-type]
