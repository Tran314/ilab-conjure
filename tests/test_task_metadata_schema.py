from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from codex_image.webui.storage import TaskStorage
from codex_image.webui.task_metadata_schema import (
    TaskMetadata,
    TaskMetadataValidationError,
)


class TaskMetadataSchemaTests(unittest.TestCase):
    def test_write_metadata_rejects_missing_task_id(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = TaskStorage(Path(tmp) / "outputs")
            task = storage.create_task("generate")
            with self.assertRaises(TaskMetadataValidationError):
                storage.write_metadata(task.task_id, {"status": "queued"})
            self.assertFalse(storage.metadata_path(task.task_id).exists())

    def test_write_metadata_rejects_wrong_field_types(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = TaskStorage(Path(tmp) / "outputs")
            task = storage.create_task("generate")
            for broken in (
                {"task_id": task.task_id, "status": ["queued"]},
                {"task_id": task.task_id, "params": [1, 2]},
                {"task_id": task.task_id, "generation_snapshot": [1]},
            ):
                with self.subTest(broken=broken), self.assertRaises(TaskMetadataValidationError):
                    storage.write_metadata(task.task_id, broken)

    def test_write_metadata_rejects_non_dict_payload(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = TaskStorage(Path(tmp) / "outputs")
            task = storage.create_task("generate")
            with self.assertRaises(TypeError):
                storage.write_metadata(task.task_id, ["task_id", task.task_id])  # type: ignore[arg-type]

    def test_lenient_mode_passes_unknown_keys_through(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = TaskStorage(Path(tmp) / "outputs")
            task = storage.create_task("generate")
            storage.write_metadata(
                task.task_id,
                {"task_id": task.task_id, "status": "queued", "future_unknown_field": {"x": 1}},
            )
            persisted = json.loads(storage.metadata_path(task.task_id).read_text(encoding="utf-8"))
            self.assertEqual(persisted["future_unknown_field"], {"x": 1})

    def test_round_trip_bytes_are_unchanged_by_schema(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = TaskStorage(Path(tmp) / "outputs")
            task = storage.create_task("generate")
            payload = {
                "task_id": task.task_id,
                "status": "completed",
                "prompt": "round trip",
                "generated_count": 2,
                "outputs": [{"index": 1, "status": "completed", "file": "a.png"}],
            }
            storage.write_metadata(task.task_id, dict(payload))
            persisted = json.loads(storage.metadata_path(task.task_id).read_text(encoding="utf-8"))
            for key, value in payload.items():
                self.assertEqual(persisted[key], value)
            read_back = storage.read_metadata(task.task_id)
            self.assertIsInstance(read_back, TaskMetadata)
            self.assertIsInstance(read_back, dict)
            self.assertEqual(dict(read_back), persisted)

    def test_task_metadata_validates_on_construction(self) -> None:
        with self.assertRaises(TaskMetadataValidationError):
            TaskMetadata({"status": "queued"})
        with self.assertRaises(TaskMetadataValidationError):
            TaskMetadata({"task_id": "t", "attempts": "many"})
        valid = TaskMetadata({"task_id": "t", "attempts": 3, "unknown_extra": True})
        self.assertEqual(valid["attempts"], 3)
        self.assertEqual(valid["unknown_extra"], True)

    def test_mutate_metadata_validates_mutations_before_persist(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = TaskStorage(Path(tmp) / "outputs")
            task = storage.create_task("generate")
            storage.write_metadata(task.task_id, {"task_id": task.task_id, "status": "queued"})
            with self.assertRaises(TaskMetadataValidationError):
                storage.mutate_metadata(task.task_id, lambda current: current.update(generated_count="NaN"))
            persisted = json.loads(storage.metadata_path(task.task_id).read_text(encoding="utf-8"))
            self.assertNotIn("generated_count", persisted)

    def test_read_metadata_returns_schema_type_for_writers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = TaskStorage(Path(tmp) / "outputs")
            task = storage.create_task("generate")
            storage.write_metadata(task.task_id, {"task_id": task.task_id, "status": "queued"})
            metadata = storage.read_metadata(task.task_id)
            self.assertIsInstance(metadata, TaskMetadata)
            metadata["status"] = "running"
            storage.write_metadata(task.task_id, metadata)
            self.assertEqual(storage.read_metadata(task.task_id)["status"], "running")


class TaskMetadataWriterContractTests(unittest.TestCase):
    def test_no_module_bypasses_write_metadata_with_direct_file_writes(self) -> None:
        """AST guard: task metadata JSON may only be written inside storage.py.

        The single write contract (governance B4.1) is meaningless if a writer
        module opens ``metadata.json`` itself. Scan every webui module for
        direct write calls (``write_text``/``atomic_write*``) targeting
        metadata paths outside ``storage.py``.
        """
        import ast

        webui = Path("codex_image/webui")
        violations: list[str] = []
        write_calls = {"write_text", "atomic_write_text", "atomic_write_bytes"}
        for path in sorted(webui.rglob("*.py")):
            if path.name in {"storage.py", "task_metadata_schema.py"}:
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                func = node.func
                name = func.attr if isinstance(func, ast.Attribute) else (
                    func.id if isinstance(func, ast.Name) else ""
                )
                if name not in write_calls:
                    continue
                for arg in node.args:
                    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                        if "metadata.json" in arg.value and "tasks" in arg.value:
                            violations.append(f"{path}:{node.lineno}")
                    elif isinstance(arg, ast.JoinedStr):
                        rendered = "".join(
                            part.value for part in arg.values if isinstance(part, ast.Constant)
                        )
                        if "metadata.json" in rendered and "tasks" in rendered:
                            violations.append(f"{path}:{node.lineno}")
        self.assertEqual([], violations)

    def test_write_metadata_is_the_only_task_index_upsert_path_for_writers(self) -> None:
        """AST guard: writer modules must not write metadata files directly.

        Writer modules (state-ownership §1) must reach the disk through
        ``TaskStorage.write_metadata``/``mutate_metadata`` — never through a
        hand-rolled ``open()``/``json.dump`` on a metadata path.
        """
        import ast

        writer_modules = [
            "codex_image/webui/queue_runtime.py",
            "codex_image/webui/cancellation.py",
            "codex_image/webui/recovery.py",
            "codex_image/webui/task_outputs.py",
            "codex_image/webui/events.py",
            "codex_image/webui/app.py",
            "codex_image/webui/routes/tasks.py",
            "codex_image/webui/routes/generation.py",
        ]
        violations: list[str] = []
        for module in writer_modules:
            tree = ast.parse(Path(module).read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "open":
                    violations.append(f"{module}:{node.lineno} bare open()")
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in {"dump", "dumps"}:
                    writer = ast.unparse(node.func.value) if hasattr(ast, "unparse") else ""
                    if "json" in writer and len(node.args) > 1:
                        violations.append(f"{module}:{node.lineno} json.dump to file")
        self.assertEqual([], violations)


if __name__ == "__main__":
    unittest.main()
