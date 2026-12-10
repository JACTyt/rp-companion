from collections.abc import Iterator

from sqlalchemy import event
from sqlalchemy.engine import Engine as SAEngine
from sqlmodel import Session, SQLModel, create_engine

from .config import config

engine: SAEngine | None = None


def init_engine(url: str | None = None) -> SAEngine:
    global engine
    if url is None:
        config.data_dir.mkdir(parents=True, exist_ok=True)
        url = f"sqlite:///{config.db_path}"
    engine = create_engine(url, connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_conn, _):  # noqa: ANN001
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    from . import models  # noqa: F401  ensure tables are registered

    SQLModel.metadata.create_all(engine)
    _add_missing_columns(engine)
    return engine


def _add_missing_columns(eng: SAEngine) -> None:
    """create_all() never alters existing tables. Add new scalar columns with their defaults so old saves keep working."""
    with eng.begin() as conn:
        for table in SQLModel.metadata.sorted_tables:
            existing = {row[1] for row in conn.exec_driver_sql(f'PRAGMA table_info("{table.name}")')}
            for col in table.columns:
                if col.name in existing:
                    continue
                default = col.default.arg if col.default is not None and not callable(col.default.arg) else None
                literal = "NULL" if default is None else repr(default) if isinstance(default, str) else str(int(default) if isinstance(default, bool) else default)
                ddl = f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {col.type.compile(eng.dialect)} DEFAULT {literal}'
                conn.exec_driver_sql(ddl)


def new_session() -> Session:
    assert engine is not None, "init_engine() not called"
    return Session(engine, expire_on_commit=False)


def get_db() -> Iterator[Session]:
    with new_session() as db:
        yield db
