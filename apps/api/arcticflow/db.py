import os

from sqlalchemy import URL, create_engine

database_url = URL.create(
    "postgresql+psycopg",
    username=os.environ.get("DB_USER", "arcticflow"),
    password=os.environ.get("DB_PASSWORD"),
    host=os.environ.get("DB_HOST", "localhost"),
    database=os.environ.get("DB_NAME", "arcticflow"),
)
engine = create_engine(database_url, pool_pre_ping=True, connect_args={"connect_timeout": 2})
