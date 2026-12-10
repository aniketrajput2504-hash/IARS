import os
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect
from tests.unit.test_models import EXPECTED_TABLES

BACKEND_DIR = Path(__file__).resolve().parents[2]


def _make_alembic_config(sqlalchemy_url: str) -> Config:
    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "app" / "migrations"))
    cfg.set_main_option("version_path_separator", "os")
    cfg.set_main_option("sqlalchemy.url", sqlalchemy_url)
    return cfg


def test_alembic_upgrade_downgrade_sqlite_preliminary(tmp_path: Path) -> None:
    """Preliminary reversibility smoke check against SQLite.

    Does NOT substitute for live PostgreSQL migration verification.
    """
    db_path = tmp_path / "alembic_prelim.db"
    url = f"sqlite:///{db_path.as_posix()}"
    cfg = _make_alembic_config(url)

    command.upgrade(cfg, "head")
    engine = create_engine(url)
    assert set(inspect(engine).get_table_names()) == EXPECTED_TABLES | {"alembic_version"}

    command.downgrade(cfg, "base")
    assert set(inspect(engine).get_table_names()) == {"alembic_version"}

    command.upgrade(cfg, "head")
    assert set(inspect(engine).get_table_names()) == EXPECTED_TABLES | {"alembic_version"}
    engine.dispose()


@pytest.mark.postgres
def test_alembic_upgrade_downgrade_live_postgres() -> None:
    """Full PostgreSQL migration verification (runs when TEST_POSTGRES_URL is set)."""
    pg_url = os.getenv("TEST_POSTGRES_URL")
    if not pg_url:
        pytest.skip("TEST_POSTGRES_URL not set; PostgreSQL integration test pending.")

    cfg = _make_alembic_config(pg_url)
    command.upgrade(cfg, "head")
    engine = create_engine(pg_url)
    assert set(inspect(engine).get_table_names()) >= EXPECTED_TABLES
    command.downgrade(cfg, "base")
    assert not (set(inspect(engine).get_table_names()) & EXPECTED_TABLES)
    command.upgrade(cfg, "head")
    engine.dispose()
