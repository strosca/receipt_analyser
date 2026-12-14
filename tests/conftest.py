import pytest


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("APP_PASSWORD", "geheim")
    from app import categorizer
    from app.config import get_settings
    get_settings.cache_clear()
    categorizer._invalidate_index()
    yield
    get_settings.cache_clear()
    categorizer._invalidate_index()
