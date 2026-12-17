import pytest


@pytest.fixture(autouse=True)
def _isolated_test_db(tmp_path, monkeypatch):
    """Run every test against a fresh temporary SQLite database without local .env side effects."""
    db_file = tmp_path / "test_smart_dukaan.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file.as_posix()}")

    import app.core.config as cfg
    import app.db.base as db_base

    monkeypatch.setitem(cfg.Settings.model_config, "env_file", None)
    cfg.get_settings.cache_clear()
    # Rebuild async engine for the temp test database URL
    new_engine = db_base._build_engine()
    db_base.engine = new_engine
    db_base.AsyncSessionLocal.configure(bind=new_engine)
    yield
    cfg.get_settings.cache_clear()
