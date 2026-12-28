"""Fact store that persists across sessions."""
from __future__ import annotations

import os
import re
import sqlite3
import time
from typing import Optional

try:
    from ..config import MEMORY_DB_PATH
    _BASE_DIR = os.path.dirname(MEMORY_DB_PATH)
except Exception:
    _BASE_DIR = os.path.join(os.path.expanduser("~"), ".proxima-agent")

INSIGHTS_DB_PATH = os.path.join(_BASE_DIR, "insights.db")

_MAX_INSIGHTS = 200
_RETRIEVE_LIMIT = 8


def _connect() -> Optional[sqlite3.Connection]:
    """Opens insights database and initializes schema."""
    conn = None
    try:
        os.makedirs(os.path.dirname(INSIGHTS_DB_PATH), exist_ok=True)
        conn = sqlite3.connect(INSIGHTS_DB_PATH, timeout=5.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA busy_timeout=5000")
        except Exception:
            pass
        conn.executescript(_SCHEMA_SQL)
        conn.commit()
        return conn
    except Exception:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        return None


_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS insights (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    category        TEXT NOT NULL,
    key             TEXT NOT NULL,
    value           TEXT NOT NULL,
    confidence      REAL DEFAULT 0.8,
    hits            INTEGER DEFAULT 1,
    source_session  TEXT,
    created_at      REAL NOT NULL,
    updated_at      REAL NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_insight_catkey
    ON insights(category, key);
"""


def _safe_close(conn: Optional[sqlite3.Connection]) -> None:
    try:
        if conn:
            conn.close()
    except Exception:
        pass


class InsightStore:
    """Cross-session fact memory backed by local SQLite."""

    def save(self, category: str, key: str, value: str) -> bool:
        """Stores or updates one fact."""
        return self._save_facts([{"category": category, "key": key, "value": value}], None) == 1

    def forget(self, key: str, category: Optional[str] = None) -> int:
        """Deletes facts with this key; returns how many were removed."""
        conn = _connect()
        if not conn:
            return 0
        try:
            if category:
                cur = conn.execute("DELETE FROM insights WHERE key=? AND category=?", (key, category))
            else:
                cur = conn.execute("DELETE FROM insights WHERE key=?", (key,))
            conn.commit()
            return cur.rowcount or 0
        except Exception:
            return 0
        finally:
            _safe_close(conn)

    def get_relevant(
        self, query: str = "", limit: int = _RETRIEVE_LIMIT
    ) -> str:
        """Retrieves stored insights relevant to the query."""
        conn = _connect()
        if not conn:
            return ""
        try:
            rows = conn.execute(
                "SELECT category, key, value, hits FROM insights "
                "ORDER BY hits DESC, updated_at DESC"
            ).fetchall()

            if not rows:
                return ""

            query_words = {
                w for w in re.findall(r"\w+", (query or "").lower()) if len(w) > 2
            }

            if query_words:
                def _relevance(row) -> int:
                    haystack = (
                        f"{row['key']} {row['value']} {row['category']}".lower()
                    )
                    return sum(1 for w in query_words if w in haystack)

                selected = sorted(
                    rows, key=lambda r: (_relevance(r), r["hits"]), reverse=True
                )[:limit]
            else:
                selected = rows[:limit]

            return self._format_for_prompt(
                [{"category": r["category"], "key": r["key"], "value": r["value"]}
                 for r in selected]
            )
        except Exception:
            return ""
        finally:
            _safe_close(conn)

    def list_all(self) -> list[dict]:
        """Lists all stored insights."""
        conn = _connect()
        if not conn:
            return []
        try:
            rows = conn.execute(
                "SELECT category, key, value, hits, confidence "
                "FROM insights ORDER BY category, hits DESC"
            ).fetchall()
            return [dict(r) for r in rows]
        except Exception:
            return []
        finally:
            _safe_close(conn)

    def clear(self) -> bool:
        """Deletes all insights from database."""
        conn = _connect()
        if not conn:
            return False
        try:
            conn.execute("DELETE FROM insights")
            conn.commit()
            return True
        except Exception:
            return False
        finally:
            _safe_close(conn)

    def _save_facts(
        self, facts: list[dict], session_id: Optional[str]
    ) -> int:
        """Upserts extracted facts to insights database."""
        conn = _connect()
        if not conn:
            return 0
        try:
            count = 0
            now = time.time()
            for fact in facts:
                cat = str(fact["category"])[:30]
                key = str(fact["key"])[:80]
                value = str(fact["value"])[:500]

                existing = conn.execute(
                    "SELECT id FROM insights WHERE category=? AND key=?",
                    (cat, key),
                ).fetchone()

                if existing:
                    conn.execute(
                        "UPDATE insights SET value=?, hits=hits+1, "
                        "updated_at=?, source_session=? WHERE id=?",
                        (value, now, session_id, existing["id"]),
                    )
                else:
                    conn.execute(
                        "INSERT INTO insights "
                        "(category, key, value, confidence, hits, "
                        "source_session, created_at, updated_at) "
                        "VALUES (?,?,?,?,?,?,?,?)",
                        (cat, key, value, 0.8, 1, session_id, now, now),
                    )
                count += 1

            conn.commit()
            self._prune(conn)
            return count
        except Exception:
            return 0
        finally:
            _safe_close(conn)

    def _prune(self, conn: sqlite3.Connection) -> None:
        """Prunes oldest, least-hit insights when capacity is exceeded."""
        try:
            total = conn.execute(
                "SELECT COUNT(*) AS c FROM insights"
            ).fetchone()["c"]
            if total <= _MAX_INSIGHTS:
                return
            overflow = total - _MAX_INSIGHTS
            conn.execute(
                "DELETE FROM insights WHERE id IN ("
                "  SELECT id FROM insights "
                "  ORDER BY hits ASC, updated_at ASC LIMIT ?"
                ")",
                (overflow,),
            )
            conn.commit()
        except Exception:
            pass

    def _format_for_prompt(self, insights: list[dict]) -> str:
        """Formats insights into a injectable prompt block."""
        if not insights:
            return ""

        _cat_labels = {
            "user_pref": "Preferences",
            "workspace": "Workspace",
            "pattern": "Patterns",
        }

        by_cat: dict[str, list[dict]] = {}
        for ins in insights:
            cat = ins.get("category", "other")
            by_cat.setdefault(cat, []).append(ins)

        lines = ["[USER CONTEXT — from past interactions]"]
        for cat, items in by_cat.items():
            label = _cat_labels.get(cat, cat.replace("_", " ").title())
            lines.append(f"  {label}:")
            for item in items:
                lines.append(f"    • {item['key']}: {item['value']}")

        return "\n".join(lines)
