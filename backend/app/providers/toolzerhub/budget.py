import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from backend.app.core.exceptions import RateLimitError
class RequestBudget:
    def __init__(self, path: Path, daily_limit: int):
        self.path = path
        self.daily_limit = daily_limit
        self.path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS request_usage (
                    usage_date TEXT PRIMARY KEY,
                    request_count INTEGER NOT NULL DEFAULT 0
                )
            """)
            db.commit()
    @staticmethod
    def current_date() -> str:
        return datetime.now(timezone.utc).date().isoformat()
    def reserve(self) -> int:
        today = self.current_date()
        with closing(
            sqlite3.connect(self.path, timeout=10)
        ) as db:
            with db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute(
                    """
                    SELECT request_count
                    FROM request_usage
                    WHERE usage_date = ?
                    """,
                    (today,),
                ).fetchone()
                count = row[0] if row else 0
                if count >= self.daily_limit:
                    raise RateLimitError()
                db.execute(
                    """
                    INSERT INTO request_usage
                        (usage_date, request_count)
                    VALUES (?, 1)
                    ON CONFLICT(usage_date)
                    DO UPDATE SET
                        request_count = request_count + 1
                    """,
                    (today,),
                )
                return count + 1
    def used_today(self) -> int:
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute(
                """
                SELECT request_count
                FROM request_usage
                WHERE usage_date = ?
                """,
                (self.current_date(),),
            ).fetchone()
        return row[0] if row else 0
