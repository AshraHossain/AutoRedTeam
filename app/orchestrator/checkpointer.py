"""Durable SQLite-backed LangGraph 0.2.x checkpointer.

Persists checkpoints and pending writes in SQLite (stdlib `sqlite3`, WAL mode)
so paused HITL campaigns survive process restarts without adding external
checkpointer packages that conflict with `langgraph==0.2.28`.
"""

from __future__ import annotations

import asyncio
import random
import sqlite3
import threading
from collections.abc import AsyncIterator, Iterator, Sequence
from functools import partial
from typing import Any, cast

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import (
    WRITES_IDX_MAP,
    BaseCheckpointSaver,
    ChannelVersions,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
    SerializerProtocol,
    get_checkpoint_id,
)
from langgraph.checkpoint.serde.types import TASKS

_SCHEMA = """
CREATE TABLE IF NOT EXISTS langgraph_checkpoints (
    thread_id TEXT NOT NULL,
    checkpoint_ns TEXT NOT NULL,
    checkpoint_id TEXT NOT NULL,
    parent_checkpoint_id TEXT,
    checkpoint_type TEXT NOT NULL,
    checkpoint_blob BLOB NOT NULL,
    metadata_type TEXT NOT NULL,
    metadata_blob BLOB NOT NULL,
    PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id)
);
CREATE TABLE IF NOT EXISTS langgraph_checkpoint_writes (
    thread_id TEXT NOT NULL,
    checkpoint_ns TEXT NOT NULL,
    checkpoint_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    idx INTEGER NOT NULL,
    channel TEXT NOT NULL,
    value_type TEXT NOT NULL,
    value_blob BLOB NOT NULL,
    PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id, task_id, idx)
);
"""


def sqlite_path_from_url(database_url: str) -> str:
    """Extract a local sqlite3 file path (or ':memory:') from a SQLAlchemy URL."""
    if ":///" not in database_url:
        return ":memory:"
    path = database_url.split(":///", 1)[1]
    return path or ":memory:"


class SqliteCheckpointSaver(BaseCheckpointSaver[str]):
    """Thread-safe SQLite checkpoint saver implementing the LangGraph 0.2.x API."""

    def __init__(self, db_path: str, *, serde: SerializerProtocol | None = None) -> None:
        super().__init__(serde=serde)
        self._db_path = db_path
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        with self._lock:
            if db_path != ":memory:":
                self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA busy_timeout=5000;")
            self._conn.executescript(_SCHEMA)
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def clear(self) -> None:
        """Delete all stored checkpoints (used by test session setup)."""
        with self._lock:
            self._conn.execute("DELETE FROM langgraph_checkpoint_writes")
            self._conn.execute("DELETE FROM langgraph_checkpoints")
            self._conn.commit()

    def _fetch_writes(
        self, thread_id: str, checkpoint_ns: str, checkpoint_id: str
    ) -> list[tuple[str, str, tuple[str, bytes]]]:
        rows = self._conn.execute(
            """
            SELECT task_id, channel, value_type, value_blob
            FROM langgraph_checkpoint_writes
            WHERE thread_id = ? AND checkpoint_ns = ? AND checkpoint_id = ?
            ORDER BY idx ASC
            """,
            (thread_id, checkpoint_ns, checkpoint_id),
        ).fetchall()
        return [(task_id, ch, (vtype, bytes(vblob))) for task_id, ch, vtype, vblob in rows]

    def _build_tuple(
        self,
        thread_id: str,
        checkpoint_ns: str,
        checkpoint_id: str,
        parent_checkpoint_id: str | None,
        checkpoint_typed: tuple[str, bytes],
        metadata_typed: tuple[str, bytes],
    ) -> CheckpointTuple:
        writes = self._fetch_writes(thread_id, checkpoint_ns, checkpoint_id)
        if parent_checkpoint_id:
            parent_writes = self._fetch_writes(thread_id, checkpoint_ns, parent_checkpoint_id)
            sends = [w[2] for w in parent_writes if w[1] == TASKS]
        else:
            sends = []

        checkpoint_dict = cast(
            Checkpoint,
            {
                **self.serde.loads_typed(checkpoint_typed),
                "pending_sends": [self.serde.loads_typed(s) for s in sends],
            },
        )
        parent_config: RunnableConfig | None = (
            {
                "configurable": {
                    "thread_id": thread_id,
                    "checkpoint_ns": checkpoint_ns,
                    "checkpoint_id": parent_checkpoint_id,
                }
            }
            if parent_checkpoint_id
            else None
        )
        return CheckpointTuple(
            config={
                "configurable": {
                    "thread_id": thread_id,
                    "checkpoint_ns": checkpoint_ns,
                    "checkpoint_id": checkpoint_id,
                }
            },
            checkpoint=checkpoint_dict,
            metadata=self.serde.loads_typed(metadata_typed),
            parent_config=parent_config,
            pending_writes=[(tid, ch, self.serde.loads_typed(val)) for tid, ch, val in writes],
        )

    def get_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        thread_id = config["configurable"]["thread_id"]
        checkpoint_ns = config["configurable"].get("checkpoint_ns", "")
        checkpoint_id = get_checkpoint_id(config)
        with self._lock:
            if checkpoint_id:
                row = self._conn.execute(
                    """
                    SELECT checkpoint_id, parent_checkpoint_id, checkpoint_type,
                           checkpoint_blob, metadata_type, metadata_blob
                    FROM langgraph_checkpoints
                    WHERE thread_id = ? AND checkpoint_ns = ? AND checkpoint_id = ?
                    """,
                    (thread_id, checkpoint_ns, checkpoint_id),
                ).fetchone()
            else:
                row = self._conn.execute(
                    """
                    SELECT checkpoint_id, parent_checkpoint_id, checkpoint_type,
                           checkpoint_blob, metadata_type, metadata_blob
                    FROM langgraph_checkpoints
                    WHERE thread_id = ? AND checkpoint_ns = ?
                    ORDER BY checkpoint_id DESC
                    LIMIT 1
                    """,
                    (thread_id, checkpoint_ns),
                ).fetchone()
            if not row:
                return None
            cid, parent_id, ctype, cblob, mtype, mblob = row
            return self._build_tuple(
                thread_id,
                checkpoint_ns,
                cid,
                parent_id,
                (ctype, bytes(cblob)),
                (mtype, bytes(mblob)),
            )

    def list(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> Iterator[CheckpointTuple]:
        clauses: list[str] = []
        params: list[Any] = []
        if config:
            clauses.append("thread_id = ?")
            params.append(config["configurable"]["thread_id"])
            if (ns := config["configurable"].get("checkpoint_ns")) is not None:
                clauses.append("checkpoint_ns = ?")
                params.append(ns)
            if config_cid := get_checkpoint_id(config):
                clauses.append("checkpoint_id = ?")
                params.append(config_cid)
        if before and (before_id := get_checkpoint_id(before)):
            clauses.append("checkpoint_id < ?")
            params.append(before_id)

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        query = (
            "SELECT thread_id, checkpoint_ns, checkpoint_id, parent_checkpoint_id, "
            "checkpoint_type, checkpoint_blob, metadata_type, metadata_blob "
            f"FROM langgraph_checkpoints {where} ORDER BY checkpoint_id DESC"
        )
        with self._lock:
            rows = self._conn.execute(query, params).fetchall()
            results: list[CheckpointTuple] = []
            remaining = limit
            for row in rows:
                tid, ns, cid, parent_id, ctype, cblob, mtype, mblob = row
                metadata = self.serde.loads_typed((mtype, bytes(mblob)))
                if filter and not all(metadata.get(k) == v for k, v in filter.items()):
                    continue
                if remaining is not None:
                    if remaining <= 0:
                        break
                    remaining -= 1
                results.append(
                    self._build_tuple(
                        tid, ns, cid, parent_id, (ctype, bytes(cblob)), (mtype, bytes(mblob))
                    )
                )
        yield from results

    def put(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        del new_versions
        c = checkpoint.copy()
        c.pop("pending_sends", None)  # type: ignore[misc]
        thread_id = config["configurable"]["thread_id"]
        checkpoint_ns = config["configurable"].get("checkpoint_ns", "")
        parent_id = config["configurable"].get("checkpoint_id")
        ctype, cblob = self.serde.dumps_typed(c)
        mtype, mblob = self.serde.dumps_typed(metadata)
        with self._lock:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO langgraph_checkpoints (
                    thread_id, checkpoint_ns, checkpoint_id, parent_checkpoint_id,
                    checkpoint_type, checkpoint_blob, metadata_type, metadata_blob
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (thread_id, checkpoint_ns, checkpoint["id"], parent_id, ctype, cblob, mtype, mblob),
            )
            self._conn.commit()
        return {
            "configurable": {
                "thread_id": thread_id,
                "checkpoint_ns": checkpoint_ns,
                "checkpoint_id": checkpoint["id"],
            }
        }

    def put_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
    ) -> None:
        thread_id = config["configurable"]["thread_id"]
        checkpoint_ns = config["configurable"].get("checkpoint_ns", "")
        checkpoint_id = config["configurable"]["checkpoint_id"]
        rows = []
        for idx, (channel, value) in enumerate(writes):
            vtype, vblob = self.serde.dumps_typed(value)
            rows.append(
                (
                    thread_id,
                    checkpoint_ns,
                    checkpoint_id,
                    task_id,
                    WRITES_IDX_MAP.get(channel, idx),
                    channel,
                    vtype,
                    vblob,
                )
            )
        with self._lock:
            self._conn.executemany(
                """
                INSERT OR REPLACE INTO langgraph_checkpoint_writes (
                    thread_id, checkpoint_ns, checkpoint_id, task_id,
                    idx, channel, value_type, value_blob
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
            self._conn.commit()

    async def aget_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        return await asyncio.get_running_loop().run_in_executor(None, self.get_tuple, config)

    async def alist(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> AsyncIterator[CheckpointTuple]:
        items = await asyncio.get_running_loop().run_in_executor(
            None,
            lambda: list(self.list(config, filter=filter, before=before, limit=limit)),
        )
        for item in items:
            yield item

    async def aput(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        return await asyncio.get_running_loop().run_in_executor(
            None, self.put, config, checkpoint, metadata, new_versions
        )

    async def aput_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
    ) -> None:
        await asyncio.get_running_loop().run_in_executor(
            None, partial(self.put_writes, config, writes, task_id)
        )

    def get_next_version(self, current: str | None, channel: Any) -> str:
        del channel
        if current is None:
            current_v = 0
        elif isinstance(current, int):
            current_v = current
        else:
            current_v = int(current.split(".")[0])
        return f"{current_v + 1:032}.{random.random():016}"
