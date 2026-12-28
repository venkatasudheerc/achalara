"""The engine's own settings: only the names it reads.

Read from ``saa/.env`` locally and from the container's environment on the
server, where ``deploy/docker-compose.yml`` builds ``SAA_DATABASE_URL`` from
``SAA_ENGINE_USER`` and ``SAA_ENGINE_PASSWORD``. Never the app's settings.
"""
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# saa/saa/config.py → saa/.env
_ENV_FILE = Path(__file__).resolve().parents[1] / ".env"


class SaaSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=str(_ENV_FILE), extra="ignore")

    # The engine's own login (deploy/create-saa-login.sh): owns the saa schema,
    # reads only what it is granted, and nothing in public or perf.
    saa_database_url: str = ""
    # The engine's own Claude key, so its cost shows on its own. Empty: the SDK's other
    # credentials (an `ant auth login` profile) are used.
    anthropic_api_key: str = ""
    log_level: str = "INFO"

    @field_validator("saa_database_url")
    @classmethod
    def _postgresql_scheme(cls, url: str) -> str:
        """Some hosts hand out ``postgres://``; SQLAlchemy only knows ``postgresql://``."""
        if url.startswith("postgres://"):
            return "postgresql://" + url[len("postgres://") :]
        return url

    @property
    def url(self) -> str:
        if not self.saa_database_url:
            raise ValueError("Set SAA_DATABASE_URL to the engine's own login")
        return self.saa_database_url


settings = SaaSettings()
