"""
engine/research/localdb.py
A tiny MongoDB look-alike on one SQLite file, so Company Intel research works without installing MongoDB.
It implements only what Company Intel calls (find / find_one / update_one / replace_one / delete_one /
count_documents / create_index, with $set, $setOnInsert, $or, $in, $nin, $ne, $gt, $gte, $lt, $lte, $exists).
Sending emails still needs MongoDB (its "never email twice" ledger relies on real atomic updates).
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import uuid
from datetime import UTC, datetime
from typing import Any

_MISSING = object()


def _encode(o: Any):
    if isinstance(o, datetime):
        return {"$date": (o if o.tzinfo else o.replace(tzinfo=UTC)).isoformat()}
    return str(o)


def _decode(d: dict):
    if set(d) == {"$date"}:
        return datetime.fromisoformat(d["$date"])
    return d


def _dumps(doc: dict) -> str:
    return json.dumps(doc, default=_encode, ensure_ascii=False)


def _loads(text: str) -> dict:
    return json.loads(text, object_hook=_decode)


def _aware(v):
    return v.replace(tzinfo=UTC) if isinstance(v, datetime) and v.tzinfo is None else v


def _get(doc: Any, path: str):
    for part in path.split("."):
        if not isinstance(doc, dict) or part not in doc:
            return _MISSING
        doc = doc[part]
    return doc


def _eq(val, want) -> bool:
    val, want = _aware(val), _aware(want)
    return val == want or (isinstance(val, list) and not isinstance(want, list) and want in val)


def _op(op: str, val, arg) -> bool:
    val, arg = _aware(val), _aware(arg)
    if op == "$exists":
        return (val is not _MISSING) == bool(arg)
    if op == "$in":
        return val is not _MISSING and any(_eq(val, a) for a in arg)
    if op == "$nin":
        return val is _MISSING or not any(_eq(val, a) for a in arg)
    if op == "$ne":
        return val is _MISSING or not _eq(val, arg)
    if val is _MISSING or val is None:
        return False
    try:
        return {"$gt": val > arg, "$gte": val >= arg, "$lt": val < arg, "$lte": val <= arg}[op]
    except (TypeError, KeyError):
        return False


def _match(doc: dict, query: dict) -> bool:
    for key, want in query.items():
        if key == "$or":
            if not any(_match(doc, q) for q in want):
                return False
            continue
        val = _get(doc, key)
        if isinstance(want, dict) and want and all(k.startswith("$") for k in want):
            if not all(_op(op, val, arg) for op, arg in want.items()):
                return False
        elif val is _MISSING or not _eq(val, want):
            return False
    return True


def _project(doc: dict, projection: dict | None) -> dict:
    if not projection:
        return doc
    wanted = {k for k, v in projection.items() if v and k != "_id"}
    if wanted:
        out = {k: doc[k] for k in wanted if k in doc}
        if projection.get("_id", 1) and "_id" in doc:
            out["_id"] = doc["_id"]
        return out
    return {k: v for k, v in doc.items() if not (k in projection and not projection[k])}


def _set_path(doc: dict, path: str, value) -> None:
    parts = path.split(".")
    for p in parts[:-1]:
        nxt = doc.get(p)
        if not isinstance(nxt, dict):
            nxt = doc[p] = {}
        doc = nxt
    doc[parts[-1]] = value


class UpdateResult:
    def __init__(self, matched: int, modified: int, upserted_id=None):
        self.matched_count, self.modified_count, self.upserted_id = matched, modified, upserted_id


class Cursor:
    def __init__(self, docs: list[dict]):
        self._docs = docs

    def sort(self, key, direction: int = 1):
        pairs = key if isinstance(key, list) else [(key, direction)]
        for field, d in reversed(pairs):
            def k(doc, field=field):
                v = _get(doc, field)
                v = None if v is _MISSING else _aware(v)
                return (v is not None, v if isinstance(v, (int, float, str, datetime)) else str(v or ""))
            try:
                self._docs.sort(key=k, reverse=d < 0)
            except TypeError:
                self._docs.sort(key=lambda doc, f=field: str(_get(doc, f)), reverse=d < 0)  # type: ignore[misc]
        return self

    def limit(self, n: int):
        self._docs = self._docs[:n] if n else self._docs
        return self

    def __iter__(self):
        return iter(self._docs)


class Collection:
    def __init__(self, client: LocalClient, name: str):
        self._c, self._name = client, name

    def _candidates(self, query: dict) -> list[dict]:
        """Rows that can match: a simple equality on a top-level field narrows the scan inside SQLite."""
        sql = "SELECT body FROM docs WHERE coll = ?"
        args: list[Any] = [self._name]
        for key, want in query.items():
            if key.isidentifier() and isinstance(want, (str, int)) and not isinstance(want, bool):
                sql += f" AND (json_extract(body, '$.{key}') = ? OR json_type(body, '$.{key}') = 'array')"   # arrays: contains
                args.append(want)
        with self._c.lock:
            rows = self._c.conn.execute(sql, args).fetchall()
        return [_loads(r[0]) for r in rows]

    def _save(self, doc: dict) -> None:
        with self._c.lock:
            self._c.conn.execute("INSERT OR REPLACE INTO docs(coll, id, body) VALUES (?,?,?)",
                                 (self._name, str(doc["_id"]), _dumps(doc)))
            self._c.conn.commit()

    def create_index(self, keys, unique: bool = False, **_kw) -> None:
        first = keys if isinstance(keys, str) else keys[0][0]
        if re.fullmatch(r"\w+", first):
            name = "ix_" + hashlib.md5(f"{self._name}.{first}".encode()).hexdigest()[:10]
            with self._c.lock:
                self._c.conn.execute(f"CREATE INDEX IF NOT EXISTS {name} ON docs(coll, json_extract(body, '$.{first}'))")
                self._c.conn.commit()

    def find(self, query: dict | None = None, projection: dict | None = None) -> Cursor:
        docs = [_project(d, projection) for d in self._candidates(query or {}) if _match(d, query or {})]
        return Cursor(docs)

    def find_one(self, query: dict | None = None, projection: dict | None = None, sort=None) -> dict | None:
        cur = self.find(query, projection)
        if sort:
            cur.sort(sort)
        return next(iter(cur), None)

    def count_documents(self, query: dict) -> int:
        return sum(1 for d in self._candidates(query) if _match(d, query))

    def update_one(self, query: dict, update: dict, upsert: bool = False) -> UpdateResult:
        existing = next((d for d in self._candidates(query) if _match(d, query)), None)
        inserted = existing is None
        found: dict = existing or {}
        if inserted:
            if not upsert:
                return UpdateResult(0, 0)
            found = {k: v for k, v in query.items() if not k.startswith("$") and not isinstance(v, dict)}
            found.setdefault("_id", uuid.uuid4().hex)
            for k, v in (update.get("$setOnInsert") or {}).items():
                _set_path(found, k, v)
        for k, v in (update.get("$set") or {}).items():
            _set_path(found, k, v)
        self._save(found)
        return UpdateResult(0 if inserted else 1, 0 if inserted else 1, found["_id"] if inserted else None)

    def replace_one(self, query: dict, doc: dict, upsert: bool = False) -> UpdateResult:
        found = next((d for d in self._candidates(query) if _match(d, query)), None)
        if found is None and not upsert:
            return UpdateResult(0, 0)
        new = dict(doc)
        new["_id"] = (found or {}).get("_id") or doc.get("_id") or uuid.uuid4().hex
        self._save(new)
        return UpdateResult(int(found is not None), int(found is not None), None if found else new["_id"])

    def delete_one(self, query: dict):
        found = next((d for d in self._candidates(query) if _match(d, query)), None)
        if found:
            with self._c.lock:
                self._c.conn.execute("DELETE FROM docs WHERE coll = ? AND id = ?", (self._name, str(found["_id"])))
                self._c.conn.commit()
        return found is not None


class _Database:
    def __init__(self, client: LocalClient, name: str):
        self._c, self._name = client, name

    def __getitem__(self, coll: str) -> Collection:
        return Collection(self._c, f"{self._name}.{coll}")


class _Admin:
    def command(self, *_a, **_kw) -> dict:
        return {"ok": 1}


class LocalClient:
    """Stands in for pymongo.MongoClient: client[db][collection]."""

    local = True

    def __init__(self, path: str):
        import os
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self.path = path
        self.lock = threading.Lock()
        # timeout: a run in another terminal may be writing; wait for it instead of failing after 5 s
        self.conn = sqlite3.connect(path, check_same_thread=False, timeout=30)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("CREATE TABLE IF NOT EXISTS docs(coll TEXT, id TEXT, body TEXT, PRIMARY KEY(coll, id))")
        self.admin = _Admin()

    def __getitem__(self, db: str) -> _Database:
        return _Database(self, db)

    def close(self) -> None:
        with self.lock:
            self.conn.close()
