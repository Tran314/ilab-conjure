"""Round-trip fuzz test for the backup_core extraction (batch 2).

Exports randomized task sets through the history-backup pipeline and restores
them into a fresh target, verifying content integrity end to end. Exercises
the shared chunked-upload state machine across randomized multi-chunk splits
and the shared zip validation/packing machinery on randomized member mixes.
"""

from __future__ import annotations

import hashlib
import json
import random
import tempfile
import unittest
from pathlib import Path

from codex_image.webui.gallery_storage import GalleryStorage
from codex_image.webui.history_backup_export import HistoryBackupExportService
from codex_image.webui.history_backup_import import HistoryBackupImportService
from codex_image.webui.history_backup_plan import BackupExportScope, TaskBackupPlanner
from codex_image.webui.reference_assets import ReferenceAssetStorage
from codex_image.webui.reference_files import ReferenceFileStorage
from codex_image.webui.storage import TaskStorage
from tests.test_webui_history_backup_import import _png_bytes


def _planner(root: Path) -> TaskBackupPlanner:
    return TaskBackupPlanner(
        TaskStorage(root / "outputs", input_root=root / "inputs", source_data_root=root / "source"),
        GalleryStorage(root / "gallery"),
        ReferenceAssetStorage(root / "assets"),
        ReferenceFileStorage(root / "files"),
    )


class _DirectExecutor:
    def submit(self, function, *args, **kwargs):
        function(*args, **kwargs)


class BackupRoundtripFuzzTests(unittest.TestCase):
    def test_random_task_sets_roundtrip_through_chunked_upload(self) -> None:
        rng = random.Random(20261128)
        for iteration in range(6):
            with self.subTest(iteration=iteration), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                source, target = _planner(root / "source"), _planner(root / "target")
                png = _png_bytes((rng.randrange(256), rng.randrange(256), rng.randrange(256)))
                expected: dict[str, dict[str, object]] = {}
                task_count = rng.randrange(1, 5)
                for _ in range(task_count):
                    storage = source.task_storage
                    task_id = storage.create_task("generate").task_id
                    filename = storage.output_file(storage.write_output(task_id, png, "png"))
                    prompt = f"fuzz-{iteration}-{task_id}-{rng.randrange(10**6)}"
                    favorite = rng.random() < 0.5
                    outputs = rng.randrange(1, 3)
                    metadata = {
                        "task_id": task_id,
                        "status": "completed",
                        "created_at": "2026-09-16T00:00:00Z",
                        "prompt": prompt,
                        "prompt_for_model": prompt,
                        "output_file": filename,
                        "output_files": [filename] * outputs,
                        "outputs": [
                            {"index": index + 1, "status": "completed", "file": filename, "revised_prompt": prompt}
                            for index in range(outputs)
                        ],
                    }
                    storage.write_metadata(task_id, metadata)
                    storage.write_request(task_id, {"prompt": prompt})
                    expected[task_id] = {"prompt": prompt, "png": png}

                exporter = HistoryBackupExportService(
                    source, root / "exports", executor=_DirectExecutor(), min_free_bytes=0, free_ratio=0
                )
                job = exporter.create(BackupExportScope("selected", tuple(expected)))
                self.assertEqual("ready", job.status)
                payload = exporter.claim_download(job.job_id).read_bytes()

                importer = HistoryBackupImportService(target, root / "imports", min_free_bytes=0, free_ratio=0)
                session = importer.create("fuzz.zip", len(payload))
                # randomized multi-chunk upload through the shared state machine
                offset = 0
                while offset < len(payload):
                    size = min(len(payload) - offset, rng.randrange(1, 4096))
                    chunk = payload[offset : offset + size]
                    updated = importer.append_chunk(
                        session.session_id, offset, chunk, hashlib.sha256(chunk).hexdigest()
                    )
                    offset += size
                self.assertEqual("uploaded", updated.status)
                preview = importer.validate(session.session_id)
                self.assertEqual(len(preview.restorable), len(expected))
                self.assertEqual(preview.invalid, ())
                result = importer.restore(session.session_id)
                self.assertEqual(len(result.restored), len(expected), iteration)
                self.assertEqual(result.failed, ())
                for task_id, want in expected.items():
                    metadata = target.task_storage.read_metadata(task_id)
                    self.assertEqual(metadata.get("prompt"), want["prompt"])
                    restored_png = target.task_storage.output_path(metadata["output_file"]).read_bytes()
                    self.assertEqual(hashlib.sha256(restored_png).hexdigest(), hashlib.sha256(png).hexdigest())

    def test_chunk_retry_after_final_chunk_is_idempotent(self) -> None:
        rng = random.Random(7)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, target = _planner(root / "source"), _planner(root / "target")
            png = _png_bytes((1, 2, 3))
            storage = source.task_storage
            task_id = storage.create_task("generate").task_id
            filename = storage.output_file(storage.write_output(task_id, png, "png"))
            storage.write_metadata(task_id, {
                "task_id": task_id, "status": "completed", "created_at": "2026-09-16T00:00:00Z",
                "prompt": "retry", "output_file": filename, "output_files": [filename],
                "outputs": [{"index": 1, "status": "completed", "file": filename}],
            })
            storage.write_request(task_id, {"prompt": "retry"})
            exporter = HistoryBackupExportService(
                source, root / "exports", executor=_DirectExecutor(), min_free_bytes=0, free_ratio=0
            )
            job = exporter.create(BackupExportScope("selected", (task_id,)))
            payload = exporter.claim_download(job.job_id).read_bytes()

            importer = HistoryBackupImportService(target, root / "imports", min_free_bytes=0, free_ratio=0)
            session = importer.create("retry.zip", len(payload))
            split = rng.randrange(1, len(payload))
            first, second = payload[:split], payload[split:]
            importer.append_chunk(session.session_id, 0, first, hashlib.sha256(first).hexdigest())
            # duplicate the first chunk at its original offset: idempotent retry
            retried = importer.append_chunk(session.session_id, 0, first, hashlib.sha256(first).hexdigest())
            self.assertEqual(len(first), retried.uploaded_bytes)
            final = importer.append_chunk(session.session_id, split, second, hashlib.sha256(second).hexdigest())
            self.assertEqual("uploaded", final.status)
            # retry the final chunk too
            again = importer.append_chunk(session.session_id, split, second, hashlib.sha256(second).hexdigest())
            self.assertEqual("uploaded", again.status)
            preview = importer.validate(session.session_id)
            self.assertEqual(len(preview.restorable), 1)


if __name__ == "__main__":
    unittest.main()
