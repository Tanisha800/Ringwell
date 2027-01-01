"""Settings read from environment variables or the .env file in the repo root."""

from pathlib import Path
from typing import Any, Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


class DatabaseSettings(BaseSettings):
    """How to reach PostgreSQL. The defaults match docker-compose.yml."""

    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_prefix="DB_",
        env_ignore_empty=True,
        extra="ignore",
        # Otherwise an error about one setting prints the others, including passwords.
        hide_input_in_errors=True,
    )

    host: str = "127.0.0.1"
    port: int = 5433
    name: str = "ringwell"
    sslmode: str = "prefer"

    app_user: str = "ringwell_app"
    app_password: SecretStr

    # Only migrations and tests use the owner role, so the running app can omit its password.
    owner_user: str = "ringwell_owner"
    owner_password: SecretStr | None = None

    def app_connection(self) -> dict[str, Any]:
        """Connection arguments for the restricted role used by the running app."""
        return self._connection(self.app_user, self.app_password)

    def owner_connection(self) -> dict[str, Any]:
        """Connection arguments for the role that owns the tables."""
        if self.owner_password is None:
            raise ValueError("DB_OWNER_PASSWORD is not set")
        return self._connection(self.owner_user, self.owner_password)

    def _connection(self, user: str, password: SecretStr) -> dict[str, Any]:
        return {
            "host": self.host,
            "port": self.port,
            "dbname": self.name,
            "sslmode": self.sslmode,
            "user": user,
            "password": password.get_secret_value(),
        }


class LLMSettings(BaseSettings):
    """Which language model to use. Only the chosen provider needs a key."""

    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_prefix="LLM_",
        env_ignore_empty=True,
        extra="ignore",
        populate_by_name=True,
    )

    provider: Literal["gemini", "groq"] = "gemini"
    # Leave unset to use the provider's default model in llm.py.
    model: str | None = None

    # These keep the names used in the providers' own documentation.
    google_api_key: SecretStr | None = Field(default=None, validation_alias="GOOGLE_API_KEY")
    groq_api_key: SecretStr | None = Field(default=None, validation_alias="GROQ_API_KEY")
