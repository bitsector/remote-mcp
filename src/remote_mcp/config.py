from typing import Annotated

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

    @field_validator("allowed_tables", mode="before")
    @classmethod
    def _split(cls, value: object) -> object:
        if isinstance(value, str):
            return frozenset(t.strip() for t in value.split(",") if t.strip())
        return value

    @property
    def rest_url(self) -> str:
        return f"https://{self.supabase_project_ref}.supabase.co/rest/v1"
