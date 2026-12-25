import os
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker, DeclarativeBase

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./krikbuzz.db")
connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, connect_args=connect_args, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)

class Base(DeclarativeBase):
    pass

def migrate_schema():
    columns = {column["name"] for column in inspect(engine).get_columns("matches")}
    with engine.begin() as connection:
        if "current_innings" not in columns:
            connection.execute(text(
                "ALTER TABLE matches ADD COLUMN current_innings INTEGER NOT NULL DEFAULT 1"
            ))
        if "result" not in columns:
            connection.execute(text("ALTER TABLE matches ADD COLUMN result VARCHAR(160)"))

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
