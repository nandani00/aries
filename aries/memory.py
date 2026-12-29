"""Persistent memory and conversation history manager for ARIES."""

from __future__ import annotations

import re
import time
from typing import Any, Dict, List, Optional

from aries.database import Database


MEMORY_CATEGORIES = [
    "fact",
    "preference",
    "routine",
    "goal",
    "project",
    "boundary",
    "note",
]

# Regex for explicit user memory directives (e.g. "remember that I hate mornings")
_EXPLICIT_REMEMBER_PATTERNS = [
    re.compile(r"^\s*(?:please\s+)?remember(?:\s+that)?\s+(.+)$", re.IGNORECASE),
    re.compile(r"^\s*(?:don't|do not)\s+forget(?:\s+that)?\s+(.+)$", re.IGNORECASE),
    re.compile(r"^\s*note\s+that\s+(.+)$", re.IGNORECASE),
    re.compile(r"^\s*save\s+to\s+memory[:\s]+(.+)$", re.IGNORECASE),
]


class MemoryManager:
    """Manages explicit memories and conversation history without fabrication."""

    def __init__(self, db: Database) -> None:
        self.db = db

    # ── Memories CRUD ────────────────────────────────────────────────────────

    def add_memory(
        self,
        content: str,
        category: str = "fact",
        importance: int = 3,
        source: str = "user",
    ) -> int:
        clean = content.strip()
        if not clean:
            raise ValueError("Memory content cannot be empty.")
        if category not in MEMORY_CATEGORIES:
            category = "note"
        importance = max(1, min(5, int(importance)))
        now = time.time()

        # Avoid exact duplicates (case-insensitive)
        existing = self.db.fetch_one(
            "SELECT id FROM memories WHERE LOWER(TRIM(content)) = LOWER(TRIM(?))",
            (clean,),
        )
        if existing:
            self.update_memory(existing["id"], content=clean, category=category, importance=importance)
            return int(existing["id"])

        return self.db.execute(
            """
            INSERT INTO memories (category, content, importance, source, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (category, clean, importance, source, now, now),
        )

    def update_memory(
        self,
        memory_id: int,
        content: Optional[str] = None,
        category: Optional[str] = None,
        importance: Optional[int] = None,
    ) -> bool:
        existing = self.db.fetch_one("SELECT * FROM memories WHERE id = ?", (memory_id,))
        if not existing:
            return False
        new_content = content.strip() if content is not None else existing["content"]
        if not new_content:
            raise ValueError("Memory content cannot be empty.")
        new_cat = category if (category and category in MEMORY_CATEGORIES) else existing["category"]
        new_imp = (
            max(1, min(5, int(importance)))
            if importance is not None
            else existing["importance"]
        )
        self.db.execute(
            """
            UPDATE memories
            SET content = ?, category = ?, importance = ?, updated_at = ?
            WHERE id = ?
            """,
            (new_content, new_cat, new_imp, time.time(), memory_id),
        )
        return True

    def delete_memory(self, memory_id: int) -> bool:
        existing = self.db.fetch_one("SELECT id FROM memories WHERE id = ?", (memory_id,))
        if not existing:
            return False
        self.db.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
        return True

    def list_memories(
        self, category: Optional[str] = None, search: str = ""
    ) -> List[Dict[str, Any]]:
        clean_q = search.strip()
        if clean_q:
            # Prefer SQLite FTS5 search; gracefully fall back to LIKE on special chars
            try:
                fts_q = " ".join(f'"{tok}"*' for tok in re.findall(r"\w+", clean_q))
                if fts_q:
                    params: List[Any] = [fts_q]
                    cat_clause = ""
                    if category and category != "all":
                        cat_clause = "AND m.category = ?"
                        params.append(category)
                    return self.db.fetch_all(
                        f"""
                        SELECT m.* FROM memories m
                        JOIN memories_fts f ON f.rowid = m.id
                        WHERE memories_fts MATCH ? {cat_clause}
                        ORDER BY m.importance DESC, m.updated_at DESC
                        """,
                        tuple(params),
                    )
            except Exception:
                pass

        clauses: List[str] = []
        params = []
        if category and category != "all":
            clauses.append("category = ?")
            params.append(category)
        if clean_q:
            clauses.append("LOWER(content) LIKE ?")
            params.append(f"%{clean_q.lower()}%")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        return self.db.fetch_all(
            f"SELECT * FROM memories {where} ORDER BY importance DESC, updated_at DESC",
            tuple(params),
        )

    def prune_old_messages(self, retention_days: int = 30) -> int:
        cutoff = time.time() - (max(1, int(retention_days)) * 86400.0)
        with self.db._lock:
            cur = self.db._conn.execute("DELETE FROM messages WHERE created_at < ?", (cutoff,))
            self.db._conn.commit()
            return int(cur.rowcount or 0)

    def clear_all_memories(self) -> None:
        self.db.execute("DELETE FROM memories")

    def detect_explicit_memory(self, user_text: str) -> Optional[str]:
        """Extract content if user explicitly asks Aries to remember something."""
        for pattern in _EXPLICIT_REMEMBER_PATTERNS:
            m = pattern.match(user_text)
            if m:
                extracted = m.group(1).strip().rstrip(".")
                if len(extracted) >= 3:
                    return extracted
        return None

    def extract_memory_tags(self, text: str) -> tuple[str, List[tuple[str, str]]]:
        """
        Parse optional [[MEMORY:category|content]] tags emitted by the LLM.
        Returns (cleaned_text, [(category, content), ...]).
        """
        found: List[tuple[str, str]] = []
        pattern = re.compile(r"\[\[MEMORY:\s*([a-zA-Z_]+)\s*\|\s*(.+?)\s*\]\]", re.DOTALL)

        def _replacer(match: re.Match) -> str:
            cat = match.group(1).strip().lower()
            content = match.group(2).strip()
            if cat not in MEMORY_CATEGORIES:
                cat = "note"
            if content:
                found.append((cat, content))
            return ""

        cleaned = pattern.sub(_replacer, text).strip()
        return cleaned, found

    def format_for_prompt(self, query: str = "", max_items: int = 18) -> str:
        """Build a concise, strictly factual memory block for the AI system prompt."""
        all_mems = self.list_memories()
        if not all_mems:
            return "(No memories stored yet. Never pretend to remember facts not listed here.)"

        tokens = {t for t in re.findall(r"\w+", query.lower()) if len(t) > 2}

        def score(mem: Dict[str, Any]) -> tuple:
            words = set(re.findall(r"\w+", mem["content"].lower()))
            overlap = len(tokens & words) if tokens else 0
            return (overlap, mem["importance"], mem["updated_at"])

        ranked = sorted(all_mems, key=score, reverse=True)[:max_items]
        lines = [f"- [{m['category']}] {m['content']} (id:{m['id']})" for m in ranked]
        return "\n".join(lines)

    # ── Conversation History ─────────────────────────────────────────────────

    def add_message(
        self, role: str, content: str, mood: str = "happy", source: str = "chat"
    ) -> int:
        return self.db.execute(
            "INSERT INTO messages (role, content, mood, source, created_at) VALUES (?, ?, ?, ?, ?)",
            (role, content.strip(), mood, source, time.time()),
        )

    def get_recent_messages(self, limit: int = 20) -> List[Dict[str, Any]]:
        rows = self.db.fetch_all(
            "SELECT * FROM messages ORDER BY id DESC LIMIT ?", (limit,)
        )
        rows.reverse()
        return rows

    def get_messages_for_llm(self, limit: int = 16) -> List[Dict[str, str]]:
        rows = self.get_recent_messages(limit)
        formatted: List[Dict[str, str]] = []
        for r in rows:
            role = r["role"]
            if role in ("user", "assistant"):
                formatted.append({"role": role, "content": r["content"]})
        return formatted

    def clear_messages(self) -> None:
        self.db.execute("DELETE FROM messages")
