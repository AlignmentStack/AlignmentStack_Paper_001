from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.config import DATABASE_URL

# Every judge / direct-call worker thread holds its own session while it waits for the API, so the
# pool must be larger than the threads that can run at once (one direct-call experiment: about 7;
# with re-judges and a Batch API experiment at the same time: more). Postgres allows 100.
engine = create_engine(DATABASE_URL, pool_size=20, max_overflow=40, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass
