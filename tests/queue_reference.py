"""Reference queue-storage implementation for tests.

Behaviorally identical in-memory-of-file JSON store: the model implementation
the property test in test_webui_queue_storage_contract.py compares
SQLiteQueueStorage against, and the lightweight store QueueManager unit tests
use. Not for production — production queue persistence is SQLite only.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from codex_image.webui.storage_utils import utc_now
from codex_image.webui.store_locks import StoreLockMixin


class QueueStorage(StoreLockMixin):
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self._lock = threading.RLock()

    def read_state(self) -> dict[str, Any]:
        with self._lock:
            try:
                payload = json.loads(self.path.read_text(encoding="utf-8"))
            except FileNotFoundError:
                return self._empty_state()
            except json.JSONDecodeError:
                corrupt_path = self.path.with_name(
                    f"{self.path.stem}.corrupt.{datetime.now(UTC).strftime('%Y%m%d%H%M%S')}.{uuid.uuid4().hex}{self.path.suffix}"
                )
                try:
                    self.path.replace(corrupt_path)
                except FileNotFoundError:
                    return self._empty_state()
                return self._empty_state()

            if not isinstance(payload, dict):
                return self._empty_state()

            waiting = payload.get("waiting")
            running = payload.get("running")
            return {
                "version": 1,
                "waiting": [str(item) for item in waiting] if isinstance(waiting, list) else [],
                "running": running if isinstance(running, dict) else {},
                "updated_at": str(payload.get("updated_at") or utc_now()),
            }

    def write_state(self, state: dict[str, Any]) -> None:
        with self._lock:
            clean = {
                "version": 1,
                "waiting": [str(item) for item in state.get("waiting", [])],
                "running": state.get("running", {}) if isinstance(state.get("running"), dict) else {},
                "updated_at": utc_now(),
            }
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path: str | None = None
            try:
                with tempfile.NamedTemporaryFile(
                    mode="w",
                    encoding="utf-8",
                    delete=False,
                    dir=self.path.parent,
                    prefix=f".{self.path.name}.",
                    suffix=".tmp",
                ) as tmp:
                    tmp_path = tmp.name
                    tmp.write(json.dumps(clean, indent=2, ensure_ascii=False))
                    tmp.flush()
                    os.fsync(tmp.fileno())
                os.replace(tmp_path, self.path)
                tmp_path = None
            finally:
                if tmp_path is not None:
                    try:
                        Path(tmp_path).unlink()
                    except FileNotFoundError:
                        pass

    def enqueue(self, task_id: str) -> None:
        with self._lock:
            state = self.read_state()
            waiting = [item for item in state["waiting"] if item != task_id]
            waiting.append(task_id)
            state["waiting"] = waiting
            self.write_state(state)

    def remove_waiting(self, task_id: str) -> None:
        with self._lock:
            state = self.read_state()
            state["waiting"] = [item for item in state["waiting"] if item != task_id]
            self.write_state(state)

    def promote(self, task_id: str) -> None:
        with self._lock:
            state = self.read_state()
            if task_id not in state["waiting"]:
                raise ValueError("Task is not waiting")
            state["waiting"] = [task_id] + [item for item in state["waiting"] if item != task_id]
            self.write_state(state)

    def reorder(self, task_ids: list[str]) -> None:
        with self._lock:
            state = self.read_state()
            current = state["waiting"]
            requested = set(task_ids)
            existing = set(current)
            if (
                len(task_ids) != len(requested)
                or len(current) != len(existing)
                or len(task_ids) != len(current)
                or requested != existing
            ):
                raise ValueError("Reorder list must match waiting queue")
            state["waiting"] = list(task_ids)
            self.write_state(state)

    def pop_next(self) -> str | None:
        with self._lock:
            state = self.read_state()
            if not state["waiting"]:
                return None
            task_id = state["waiting"].pop(0)
            self.write_state(state)
            return task_id

    def set_running(
        self,
        channel_id: str,
        task_id: str,
        *,
        auth_source: str,
        account_id: str | None = None,
    ) -> None:
        with self._lock:
            state = self.read_state()
            running = dict(state["running"])
            running[channel_id] = {
                "task_id": task_id,
                "started_at": utc_now(),
                "auth_source": auth_source,
                "account_id": account_id,
            }
            state["running"] = running
            self.write_state(state)

    def clear_running(self, channel_id: str) -> None:
        with self._lock:
            state = self.read_state()
            running = dict(state["running"])
            running.pop(channel_id, None)
            state["running"] = running
            self.write_state(state)

    def claim_waiting(
        self,
        task_id: str,
        channel_id: str,
        *,
        auth_source: str,
        account_id: str | None = None,
    ) -> bool:
        with self._lock:
            state = self.read_state()
            if channel_id in state["running"]:
                return False
            if any(
                isinstance(record, dict) and record.get("task_id") == task_id
                for record in state["running"].values()
            ):
                return False
            if task_id not in state["waiting"]:
                return False
            state["waiting"] = [item for item in state["waiting"] if item != task_id]
            state["running"][channel_id] = {
                "task_id": task_id,
                "started_at": utc_now(),
                "auth_source": auth_source,
                "account_id": account_id,
            }
            self.write_state(state)
            return True

    @staticmethod
    def _empty_state() -> dict[str, Any]:
        return {"version": 1, "waiting": [], "running": {}, "updated_at": utc_now()}
