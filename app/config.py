"""Zentrale Konfiguration. Alle Werte kommen aus Umgebungsvariablen bzw. der .env-Datei."""
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_ignore_empty=True, extra="ignore")

    app_password: str = ""
    # Wie lange sich ein Gerät die Anmeldung merkt (Tage). Jeder Besuch verlängert die Frist wieder.
    remember_days: int = 400
    data_dir: Path = Path("data")

    @property
    def db_path(self) -> Path:
        return self.data_dir / "db" / "receipts.sqlite3"

    @property
    def upload_dir(self) -> Path:
        return self.data_dir / "uploads"

    @property
    def log_dir(self) -> Path:
        return self.data_dir / "logs"

    def ensure_dirs(self) -> None:
        for d in (self.db_path.parent, self.upload_dir, self.log_dir):
            d.mkdir(parents=True, exist_ok=True)


@lru_cache
def get_settings() -> Settings:
    return Settings()
