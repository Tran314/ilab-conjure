"""Property test: same operation sequence on both queue-storage
implementations yields the same logical state, while both exist.

The JSON reference implementation (tests/queue_reference.py) is the pre-B4.2
production behavior, frozen as the specification. SQLiteQueueStorage is the
production implementation. States are compared modulo the ``updated_at``
timestamp, which is wall-clock dependent, and the ``started_at``/per-record
timestamps inside running entries for the same reason.

Contract note: ``write_state`` payloads are the round-tripped shape that
``read_state`` produces — running entries are dicts. Non-dict entries are
outside the protocol contract (the implementations historically diverged
there: JSON persisted them verbatim, SQLite dropped them).
"""

from __future__ import annotations

import random
import tempfile
import unittest
from pathlib import Path
from typing import Any

from codex_image.webui.queue_storage import SQLiteQueueStorage
from tests.queue_reference import QueueStorage


def _normalize(state: dict[str, Any]) -> dict[str, Any]:
    running = {
        channel: {key: value for key, value in record.items() if key != "started_at"}
        for channel, record in sorted(state["running"].items())
    }
    return {
        "version": state["version"],
        "waiting": list(state["waiting"]),
        "running": running,
    }


def _run_operations(storage: Any, operations: list[tuple[str, tuple[Any, ...]]]) -> list[Any]:
    outcomes: list[Any] = []
    for op, args in operations:
        try:
            result = getattr(storage, op)(*args)
            outcomes.append(("ok", result) if op in {"pop_next", "claim_waiting"} else ("ok",))
        except ValueError as exc:
            outcomes.append(("error", type(exc).__name__, str(exc)))
    return outcomes


def _generate_operations(rng: random.Random, count: int) -> list[tuple[str, tuple[Any, ...]]]:
    task_ids = [f"task-{index}" for index in range(4)]
    channels = [f"api:slot-{index}" for index in range(2)]
    operations: list[tuple[str, tuple[Any, ...]]] = []
    for _ in range(count):
        kind = rng.choice(
            [
                "enqueue",
                "enqueue",
                "remove_waiting",
                "promote",
                "reorder",
                "pop_next",
                "set_running",
                "clear_running",
                "claim_waiting",
                "write_state",
            ]
        )
        task_id = rng.choice(task_ids)
        channel = rng.choice(channels)
        if kind == "enqueue":
            operations.append((kind, (task_id,)))
        elif kind == "remove_waiting":
            operations.append((kind, (task_id,)))
        elif kind == "promote":
            operations.append((kind, (task_id,)))
        elif kind == "reorder":
            shuffled = rng.sample(task_ids, rng.randint(0, len(task_ids)))
            operations.append((kind, (shuffled,)))
        elif kind == "pop_next":
            operations.append((kind, ()))
        elif kind == "set_running":
            operations.append((kind, (channel, task_id), {"auth_source": "api", "account_id": None}))
        elif kind == "clear_running":
            operations.append((kind, (channel,)))
        elif kind == "claim_waiting":
            operations.append((kind, (task_id, channel), {"auth_source": "api", "account_id": None}))
        elif kind == "write_state":
            waiting = rng.sample(task_ids, rng.randint(0, 2))
            operations.append(
                (
                    kind,
                    (
                        {
                            "waiting": waiting,
                            "running": {
                                channel: {
                                    "task_id": task_id,
                                    "started_at": "2026-01-01T00:00:00+00:00",
                                    "auth_source": "api",
                                    "account_id": None,
                                }
                            },
                        },
                    ),
                )
            )
    # uniform arg shape: (op, args, kwargs)
    uniform: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []
    for item in operations:
        if len(item) == 2:
            op, args = item
            uniform.append((op, args, {}))
        else:
            uniform.append(item)
    return uniform  # type: ignore[return-value]


def _run_uniform(storage: Any, operations: list[tuple[str, tuple[Any, ...], dict[str, Any]]]) -> list[Any]:
    outcomes: list[Any] = []
    for op, args, kwargs in operations:
        try:
            result = getattr(storage, op)(*args, **kwargs)
            outcomes.append(("ok", result) if op in {"pop_next", "claim_waiting"} else ("ok",))
        except ValueError as exc:
            outcomes.append(("error", type(exc).__name__))
    return outcomes


class QueueStoragePropertyTests(unittest.TestCase):
    def test_same_operation_sequence_yields_same_state_on_both_implementations(self) -> None:
        for seed in range(30):
            with self.subTest(seed=seed), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                reference = QueueStorage(root / "queue.json")
                sqlite = SQLiteQueueStorage(root / "queue.db")
                operations = _generate_operations(random.Random(seed), 40)

                reference_outcomes = _run_uniform(reference, operations)
                sqlite_outcomes = _run_uniform(sqlite, operations)

                self.assertEqual(
                    reference_outcomes,
                    sqlite_outcomes,
                    f"outcome divergence in seed {seed}",
                )
                self.assertEqual(
                    _normalize(reference.read_state()),
                    _normalize(sqlite.read_state()),
                    f"state divergence in seed {seed}",
                )

    def test_write_state_normalization_matches(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reference = QueueStorage(root / "queue.json")
            sqlite = SQLiteQueueStorage(root / "queue.db")
            payload = {
                "waiting": ["task-a", "task-b"],
                "running": {
                    "api:slot-a": {
                        "task_id": "task-c",
                        "started_at": "2026-01-01T00:00:00+00:00",
                        "auth_source": "api",
                        "account_id": None,
                    },
                },
            }
            reference.write_state(dict(payload))
            sqlite.write_state(dict(payload))
            reference_state = _normalize(reference.read_state())
            sqlite_state = _normalize(sqlite.read_state())

        self.assertEqual(reference_state, sqlite_state)


if __name__ == "__main__":
    unittest.main()
