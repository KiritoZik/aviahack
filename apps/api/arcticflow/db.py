import os

from sqlalchemy import URL, create_engine, event

sqlite_path = os.environ.get("ARCTICFLOW_SQLITE_PATH")
if sqlite_path:
    database_url = URL.create("sqlite+pysqlite", database=sqlite_path)
    engine = create_engine(database_url)

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _):
        connection.execute("PRAGMA foreign_keys = ON").close()
else:
    database_url = URL.create(
        "postgresql+psycopg",
        username=os.environ.get("DB_USER", "arcticflow"),
        password=os.environ.get("DB_PASSWORD"),
        host=os.environ.get("DB_HOST", "localhost"),
        database=os.environ.get("DB_NAME", "arcticflow"),
    )
    engine = create_engine(
        database_url, pool_pre_ping=True, connect_args={"connect_timeout": 2}
    )
