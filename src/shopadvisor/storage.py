"""SQLite catalogue setup and persistent session-scoped requirements."""
# L5 session memory: SQLite persistence, session isolation and reset

from contextlib import contextmanager
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

from .catalogue import seed_rows
from .models import Constraints

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB = ROOT / ".runtime" / "advisor.sqlite3"
DEFAULT_CATALOGUE = ROOT / "data" / "catalogue.csv"


class Store:
    def __init__(self, database: Path = DEFAULT_DB, catalogue: Path = DEFAULT_CATALOGUE):
        self.path = Path(database)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        catalogue = Path(catalogue)
        digest = sha256(catalogue.read_bytes()).hexdigest()
        with self.transaction() as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS products (
                sku TEXT PRIMARY KEY, category TEXT NOT NULL, brand TEXT NOT NULL,
                name TEXT NOT NULL, price INTEGER NOT NULL CHECK (price > 0),
                features TEXT NOT NULL)""")
            conn.execute("""CREATE TABLE IF NOT EXISTS sessions (
                session_id TEXT PRIMARY KEY, requirements TEXT NOT NULL)""")
            conn.execute("""CREATE TABLE IF NOT EXISTS metadata (
                key TEXT PRIMARY KEY, value TEXT NOT NULL)""")
            conn.execute("""CREATE INDEX IF NOT EXISTS product_category_price
                ON products(category, price, sku)""")
            existing = conn.execute(
                "SELECT value FROM metadata WHERE key = 'catalogue_digest'"
            ).fetchone()
            if existing is None or existing["value"] != digest:
                products = seed_rows(catalogue)
                conn.execute("DELETE FROM products")
                conn.executemany("INSERT INTO products VALUES (?, ?, ?, ?, ?, ?)", products)
                conn.execute(
                    "INSERT OR REPLACE INTO metadata VALUES ('catalogue_digest', ?)", (digest,)
                )

    @contextmanager
    def transaction(self):
        conn = sqlite3.connect(self.path, timeout=3)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    @staticmethod
    def read(conn: sqlite3.Connection, session_id: str) -> Constraints:
        row = conn.execute(
            "SELECT requirements FROM sessions WHERE session_id = ?", (session_id,)
        ).fetchone()
        return Constraints.from_dict(json.loads(row["requirements"])) if row else Constraints()

    @staticmethod
    def write(conn: sqlite3.Connection, session_id: str, state: Constraints) -> None:
        if state == Constraints():
            conn.execute("DELETE FROM sessions WHERE session_id = ?", (session_id,))
            return
        conn.execute(
            """INSERT INTO sessions(session_id, requirements) VALUES (?, ?)
               ON CONFLICT(session_id) DO UPDATE SET requirements = excluded.requirements""",
            (session_id, json.dumps(state.to_dict(), ensure_ascii=False)),
        )
