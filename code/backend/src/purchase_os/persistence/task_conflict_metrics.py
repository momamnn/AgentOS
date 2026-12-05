"""任务冲突指标：跨进程计数、按日轮转和失败率告警。"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from time import time

from purchase_os.settings import settings


class TaskConflictMetrics:
    def __init__(self, path: Path | None = None) -> None:
        found = settings()
        self.path = Path(path or found.data.metrics_db or found.data.dir / "task_conflict_metrics.sqlite3")

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, timeout=5.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA busy_timeout=5000")
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS task_conflict_metrics (
                metric TEXT PRIMARY KEY,
                value INTEGER NOT NULL,
                updated_at REAL NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS task_conflict_metric_history (
                day TEXT NOT NULL,
                metric TEXT NOT NULL,
                value INTEGER NOT NULL,
                PRIMARY KEY (day, metric)
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS task_conflict_alerts (
                day TEXT PRIMARY KEY,
                failure_rate REAL NOT NULL,
                operations INTEGER NOT NULL,
                threshold REAL NOT NULL,
                created_at REAL NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS task_conflict_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
            """
        )
        return connection

    @contextmanager
    def _session(self):
        connection = self._connect()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    @staticmethod
    def _today() -> str:
        return date.today().isoformat()

    def _rotate(self, connection: sqlite3.Connection, today: str) -> None:
        last = connection.execute(
            "SELECT value FROM task_conflict_meta WHERE key = 'last_day'"
        ).fetchone()
        current = connection.execute(
            "SELECT metric, value FROM task_conflict_metrics"
        ).fetchall()
        if last is None:
            connection.execute(
                "INSERT OR REPLACE INTO task_conflict_meta (key, value) VALUES ('last_day', ?)",
                (today,),
            )
            return
        if last["value"] == today:
            return
        for row in current:
            connection.execute(
                "INSERT INTO task_conflict_metric_history (day, metric, value) "
                "VALUES (?, ?, ?) ON CONFLICT(day, metric) DO UPDATE SET value = excluded.value",
                (last["value"], row["metric"], row["value"]),
            )
            connection.execute(
                "DELETE FROM task_conflict_metrics WHERE metric = ?",
                (row["metric"],),
            )
        connection.execute(
            "UPDATE task_conflict_meta SET value = ? WHERE key = 'last_day'",
            (today,),
        )
        days = max(1, int(settings().assistant.conflict_history_days))
        connection.execute(
            "DELETE FROM task_conflict_metric_history WHERE day < ?",
            (date.fromordinal(date.today().toordinal() - days).isoformat(),),
        )

    def increment(self, metric: str, amount: int = 1) -> None:
        with self._session() as connection:
            self._rotate(connection, self._today())
            connection.execute(
                """
                INSERT INTO task_conflict_metrics (metric, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(metric) DO UPDATE SET
                    value = value + excluded.value,
                    updated_at = excluded.updated_at
                """,
                (str(metric), int(amount), time()),
            )

    def snapshot(self) -> dict:
        with self._session() as connection:
            self._rotate(connection, self._today())
            rows = connection.execute(
                "SELECT metric, value FROM task_conflict_metrics"
            ).fetchall()
            history = connection.execute(
                "SELECT day, metric, value FROM task_conflict_metric_history "
                "ORDER BY day DESC LIMIT 100"
            ).fetchall()
            counts = {row["metric"]: int(row["value"]) for row in rows}
            operations = counts.get("operations", 0)
            failures = counts.get("final_failures", 0)
            retries = counts.get("retries", 0)
            rate = round(failures / operations, 4) if operations else 0.0
            threshold = float(settings().assistant.conflict_failure_threshold)
            minimum = int(settings().assistant.conflict_alert_min_operations)
            alert = operations >= minimum and rate >= threshold
            if alert:
                connection.execute(
                    "INSERT OR IGNORE INTO task_conflict_alerts "
                    "(day, failure_rate, operations, threshold, created_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (self._today(), rate, operations, threshold, time()),
                )
            return {
                "period": self._today(),
                "operations": operations,
                "conflicts_409": counts.get("conflicts_409", 0),
                "retries": retries,
                "final_failures": failures,
                "failure_rate": rate,
                "retry_rate": round(retries / operations, 4) if operations else 0.0,
                "alert": {
                    "active": alert,
                    "threshold": threshold,
                    "min_operations": minimum,
                    "reason": ""
                    if alert
                    else ("insufficient_operations" if operations < minimum else "below_threshold"),
                },
                "history": [
                    {"day": row["day"], "metric": row["metric"], "value": row["value"]}
                    for row in history
                ],
            }

    def alerts(self, limit: int = 30) -> list[dict]:
        with self._session() as connection:
            rows = connection.execute(
                "SELECT * FROM task_conflict_alerts "
                "ORDER BY created_at DESC LIMIT ?",
                (max(1, min(int(limit), 200)),),
            ).fetchall()
        return [dict(row) for row in rows]
