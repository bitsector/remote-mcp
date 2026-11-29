from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    # Real environment variables win over .env, so production needs no .env.
    # hide_input_in_errors: otherwise a config error prints the secret key.
    model_config = SettingsConfigDict(
        env_file=".env", extra="ignore", hide_input_in_errors=True
    )

    supabase_project_ref: str = Field(pattern=r"^[a-z]{20}$")
    supabase_secret_key: SecretStr
    # Empty means no table is reachable: deny by default.
    allowed_tables: Annotated[frozenset[str], NoDecode] = frozenset()

    host: str = "127.0.0.1"
    port: int = 8000

    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    # IANA name, e.g. UTC, Asia/Manila, Europe/Berlin. Shown as an offset in each line.
    log_timezone: str = "UTC"

    @field_validator("allowed_tables", mode="before")
    @classmethod
    def _split(cls, value: object) -> object:
        if isinstance(value, str):
            return frozenset(t.strip() for t in value.split(",") if t.strip())
        return value

    @field_validator("log_timezone")
    @classmethod
    def _known_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"unknown timezone {value!r}") from exc
        return value

    @property
    def rest_url(self) -> str:
        return f"https://{self.supabase_project_ref}.supabase.co/rest/v1"
