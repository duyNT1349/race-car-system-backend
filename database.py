from datetime import datetime
from pathlib import Path
import sqlite3
from typing import Optional

DB_PATH = Path("race_laps.db")
TXT_LOG_PATH = Path("laps_history.txt")
MAX_LAPS = 10


def get_conn() -> sqlite3.Connection:
    """Create and return a SQLite connection with row access by column name."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    """Initialize the laps table and ensure the text snapshot file exists."""
    with get_conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS laps (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                car_name TEXT NOT NULL,
                lap_time_s REAL NOT NULL,
                speed_kmh REAL,
                created_at TEXT NOT NULL
            )
            """
        )
        _write_txt_snapshot(conn)
        conn.commit()


def _trim_to_max_laps(conn: sqlite3.Connection, max_laps: int = MAX_LAPS) -> None:
    """Delete oldest rows so the table keeps at most max_laps latest records."""
    conn.execute(
        """
        DELETE FROM laps
        WHERE id NOT IN (
            SELECT id FROM laps
            ORDER BY id DESC
            LIMIT ?
        )
        """,
        (max_laps,),
    )


def _write_txt_snapshot(conn: sqlite3.Connection) -> None:
    """Write the current up-to-10 laps to a plain text file (oldest top -> newest bottom)."""
    rows = conn.execute(
        """
        SELECT id, car_name, lap_time_s, speed_kmh, created_at
        FROM laps
        ORDER BY id ASC
        """
    ).fetchall()

    lines = [
        f"=== LATEST {MAX_LAPS} LAPS (OLDEST TOP -> NEWEST BOTTOM) ===",
        f"Updated at: {datetime.now().isoformat(timespec='seconds')}",
        "Row | Car Name   | Finish Time (s) | Speed (km/h) | Recorded At",
        "-" * 70,
    ]
    for idx, row in enumerate(rows, start=1):
        speed_str = f"{row['speed_kmh']:.2f}" if row["speed_kmh"] is not None else "N/A"
        lines.append(
            f"{idx:<3} | {row['car_name']:<10} | {row['lap_time_s']:>15.3f} | "
            f"{speed_str:>12} | {row['created_at']}"
        )

    TXT_LOG_PATH.write_text("\n".join(lines), encoding="utf-8")


def add_lap(
    car_name: str,
    lap_time_s: float,
    speed_kmh: Optional[float] = None,
) -> list[dict]:
    """Insert a new lap, evict the oldest lap if count exceeds MAX_LAPS,
    refresh the text log, and return the up-to-10 laps list (newest at the end)."""
    clean_name = car_name.strip() or "Car 1"
    created_at = datetime.now().isoformat(timespec="seconds")

    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO laps (car_name, lap_time_s, speed_kmh, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (clean_name, float(lap_time_s), speed_kmh, created_at),
        )
        _trim_to_max_laps(conn, MAX_LAPS)
        _write_txt_snapshot(conn)
        conn.commit()

        rows = conn.execute(
            """
            SELECT id, car_name, lap_time_s, speed_kmh, created_at
            FROM laps
            ORDER BY id ASC
            """
        ).fetchall()

    return [dict(r) for r in rows]


def get_laps() -> list[dict]:
    """Return current laps (at most MAX_LAPS, oldest first -> newest last)."""
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT id, car_name, lap_time_s, speed_kmh, created_at
            FROM laps
            ORDER BY id ASC
            """
        ).fetchall()
    return [dict(r) for r in rows]