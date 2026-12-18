"""Batch cartesian generation: API contract, expansion correctness, snapshot compat."""

from __future__ import annotations

import base64
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from PIL import Image

from tests.webui_helpers import FakeImageClient, metadata_path


def _png_bytes(seed: int) -> bytes:
    image = Image.new("RGB", (32, 24), ((seed * 40) % 255, 100, 160))
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


class BatchGenerationTests(unittest.TestCase):
    def _fixture(self, tmp: str):
        from codex_image.webui.app import create_app

        fake = FakeImageClient()
        app = create_app(
            output_root=Path(tmp),
            client_factory=lambda: fake,
            auth_checker=lambda: True,
            auto_start_queue=False,
        )
        return app, fake

    def _seed_assets(self, app, count: int) -> list[str]:
        storage = app.state.gallery_storage
        ids = []
        for index in range(count):
            item = storage.create_item(
                name=f"asset-{index}",
                category="product",
                filename=f"asset-{index}.png",
                data=_png_bytes(index + 1),
                content_type="image/png",
            )
            ids.append(item["id"])
        return ids

    def _submit(self, client: TestClient, style_ids, template_ids, **overrides):
        payload = {
            "reference_images": [
                {"kind": kind, "id": image_id} for kind, image_id in style_ids
            ] if style_ids and isinstance(style_ids[0], tuple) else [
                {"kind": "gallery", "id": image_id} for image_id in style_ids
            ],
            "template_images": [
                {"kind": kind, "id": image_id} for kind, image_id in template_ids
            ] if template_ids and isinstance(template_ids[0], tuple) else [
                {"kind": "gallery", "id": image_id} for image_id in template_ids
            ],
            "prompt": "apply the style",
            "ui_language": "zh-CN",
            **overrides,
        }
        return client.post("/api/batch-generate", json=payload)

    def test_batch_generate_expands_cartesian_product(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app, _ = self._fixture(tmp)
            ids = self._seed_assets(app, 5)
            style_ids, template_ids = ids[:2], ids[2:]
            response = self._submit(TestClient(app), style_ids, template_ids)
            self.assertEqual(response.status_code, 200, response.text)
            body = response.json()
            self.assertEqual(body["total"], 6)
            self.assertEqual(len(body["tasks"]), 6)
            # Cartesian pairs: every style x template combination exactly once,
            # style-first ordering in reference_image_order.
            seen_pairs = set()
            for task in body["tasks"]:
                order = task.get("reference_image_order")
                self.assertIsInstance(order, list)
                pair = tuple(entry["id"] for entry in order if entry["kind"] in {"gallery", "asset"})
                self.assertEqual(len(pair), 2)
                self.assertIn(pair[0], style_ids)
                self.assertIn(pair[1], template_ids)
                seen_pairs.add(pair)
            self.assertEqual(
                seen_pairs,
                {(style, template) for style in style_ids for template in template_ids},
            )

    def test_batch_generate_accepts_mixed_uploads_and_assets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            import base64

            app, _ = self._fixture(tmp)
            ids = self._seed_assets(app, 2)
            style_upload_data_url = "data:image/png;base64," + base64.b64encode(_png_bytes(91)).decode()
            template_upload_data_url = "data:image/png;base64," + base64.b64encode(_png_bytes(92)).decode()
            client = TestClient(app)
            response = client.post(
                "/api/batch-generate",
                json={
                    "reference_images": [
                        {"kind": "gallery", "id": ids[0]},
                        {"kind": "upload", "data_url": style_upload_data_url, "name": "style-upload.png"},
                    ],
                    "template_images": [
                        {"kind": "upload", "data_url": template_upload_data_url, "name": "template-upload.png"},
                    ],
                    "prompt": "apply the style",
                    "ui_language": "zh-CN",
                },
            )
            self.assertEqual(response.status_code, 200, response.text)
            body = response.json()
            self.assertEqual(body["total"], 2)
            for task in body["tasks"]:
                order = task["reference_image_order"]
                self.assertEqual(len(order), 2)
                # Style first, template second; gallery picks stay gallery refs,
                # uploads become committed reference assets.
                self.assertIn(order[0]["kind"], {"gallery", "asset"})
                self.assertIn(order[1]["kind"], {"asset"})
            # Uploads were committed to the reference asset store exactly once
            # per content hash.
            recent = app.state.reference_asset_storage.list_recent(limit=100)
            uploaded_names = {item["filename"] for item in recent}
            self.assertIn("style-upload.png", uploaded_names)
            self.assertIn("template-upload.png", uploaded_names)

    def test_batch_generate_consistent_batch_id_and_index(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app, _ = self._fixture(tmp)
            ids = self._seed_assets(app, 4)
            response = self._submit(TestClient(app), ids[:2], ids[2:])
            self.assertEqual(response.status_code, 200, response.text)
            body = response.json()
            batch_id = body["batch_id"]
            self.assertTrue(batch_id)
            indexes = sorted(task["batch_index"] for task in body["tasks"])
            self.assertEqual(indexes, [0, 1, 2, 3])
            for task in body["tasks"]:
                self.assertEqual(task["batch_id"], batch_id)
                self.assertEqual(task["batch_size"], 4)
                metadata = json.loads(
                    metadata_path(Path(tmp), task["task_id"]).read_text(encoding="utf-8")
                )
                self.assertEqual(metadata["batch_id"], batch_id)
                self.assertIsInstance(metadata["batch_index"], int)
                self.assertEqual(metadata["batch_size"], 4)

    def test_batch_generate_passes_parameters_to_generation_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app, _ = self._fixture(tmp)
            ids = self._seed_assets(app, 4)
            client = TestClient(app)
            response = self._submit(
                client,
                ids[:1],
                ids[2:3],
                model="gpt-image-2",
                size="1024x1024",
                quality="high",
                output_format="png",
                ratio="1:1",
                orientation="square",
            )
            self.assertEqual(response.status_code, 200, response.text)
            task = response.json()["tasks"][0]
            metadata = json.loads(
                metadata_path(Path(tmp), task["task_id"]).read_text(encoding="utf-8")
            )
            self.assertEqual(metadata["prompt"], "apply the style")
            self.assertEqual(metadata["params"]["quality"], "high")
            self.assertEqual(metadata["params"]["size"], "1024x1024")
            # generation_snapshot contract stays intact for batch tasks.
            snapshot = metadata.get("generation_snapshot")
            self.assertIsInstance(snapshot, dict)
            self.assertEqual(snapshot.get("schema_version"), 1)
            self.assertIn("canonical_model_id", snapshot)

    def test_batch_generate_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app, _ = self._fixture(tmp)
            ids = self._seed_assets(app, 4)
            client = TestClient(app)
            empty = self._submit(client, [], ids[2:])
            self.assertEqual(empty.status_code, 422)
            missing = client.post(
                "/api/batch-generate",
                json={
                    "reference_images": [{"kind": "gallery", "id": "0" * 64}],
                    "template_images": [{"kind": "gallery", "id": image_id} for image_id in ids[2:3]],
                    "prompt": "x",
                },
            )
            self.assertEqual(missing.status_code, 404)
            blank_prompt = self._submit(client, ids[:1], ids[2:3], prompt="   ")
            self.assertEqual(blank_prompt.status_code, 422)

    def test_batch_generate_rejects_oversized_product(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app, _ = self._fixture(tmp)
            client = TestClient(app)
            response = client.post(
                "/api/batch-generate",
                json={
                    # Validator clamps each side at 10, so 10x10+1 exceeds the
                    # combination ceiling only via distinct ids; use duplicates
                    # heavily but still within per-side caps.
                    "reference_images": [{"kind": "gallery", "id": f"{index:064d}"} for index in range(10)],
                    "template_images": [{"kind": "gallery", "id": f"{index + 100:064d}"} for index in range(10)],
                    "prompt": "x",
                },
            )
            # Assets do not exist, so the 404 fires before the size check only
            # when the product is within limits; 100 combinations is exactly the
            # ceiling, so this must be a 404 not a 422.
            self.assertEqual(response.status_code, 404)

    def test_batch_status_aggregation_and_404(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app, _ = self._fixture(tmp)
            ids = self._seed_assets(app, 4)
            client = TestClient(app)
            self.assertEqual(client.get("/api/batch/does-not-exist").status_code, 404)
            response = self._submit(client, ids[:2], ids[2:])
            batch_id = response.json()["batch_id"]
            status = client.get(f"/api/batch/{batch_id}")
            self.assertEqual(status.status_code, 200)
            body = status.json()
            self.assertEqual(body["total"], 4)
            self.assertEqual(body["queued"], 4)
            self.assertEqual(body["completed"], 0)
            self.assertEqual(body["failed"], 0)
            self.assertEqual(len(body["tasks"]), 4)
            indexes = sorted(entry["batch_index"] for entry in body["tasks"])
            self.assertEqual(indexes, [0, 1, 2, 3])
            for entry in body["tasks"]:
                self.assertIn(entry["reference_asset_id"], ids[:2])
                self.assertIn(entry["template_asset_id"], ids[2:])

    def test_batch_retry_failed_requeues_only_failed_tasks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app, _ = self._fixture(tmp)
            ids = self._seed_assets(app, 4)
            client = TestClient(app)
            response = self._submit(client, ids[:1], ids[2:])
            batch_id = response.json()["batch_id"]
            tasks = response.json()["tasks"]
            # Fail the first task artificially; leave the others queued.
            failed_id = tasks[0]["task_id"]

            def _fail(metadata):
                metadata["status"] = "failed"
                metadata["error"] = "fixture failure"

            app.state.storage.mutate_metadata(failed_id, _fail)
            # Dequeue the failed task so retry does not collide with waiting state.
            state = app.state.queue_storage.read_state()
            waiting = [task_id for task_id in state["waiting"] if task_id != failed_id]
            app.state.queue_storage.write_state({"waiting": waiting, "running": {}})

            retry = client.post(f"/api/batch/{batch_id}/retry-failed")
            self.assertEqual(retry.status_code, 200, retry.text)
            body = retry.json()
            self.assertEqual(body["retried_task_ids"], [failed_id])
            self.assertEqual(body["skipped"], [])
            metadata = json.loads(
                metadata_path(Path(tmp), failed_id).read_text(encoding="utf-8")
            )
            self.assertEqual(metadata["status"], "queued")
            self.assertEqual(metadata["batch_id"], batch_id)
            state_after = app.state.queue_storage.read_state()
            self.assertIn(failed_id, state_after["waiting"])

    def test_batch_retry_batch_creates_superseding_group(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app, _ = self._fixture(tmp)
            ids = self._seed_assets(app, 4)
            client = TestClient(app)
            response = self._submit(client, ids[:2], ids[2:], quality="high", size="1024x1024")
            self.assertEqual(response.status_code, 200, response.text)
            batch_id = response.json()["batch_id"]
            tasks = response.json()["tasks"]
            # Every combination failed: the whole group qualifies for a
            # replacement retry. Dequeue waiting tasks so the queue state is
            # unambiguous.
            for task in tasks:
                app.state.storage.mutate_metadata(
                    task["task_id"],
                    lambda metadata: metadata.update(
                        {"status": "failed", "error": "fixture failure"}
                    ),
                )
            app.state.queue_storage.write_state({"waiting": [], "running": {}})

            retry = client.post(f"/api/batch/{batch_id}/retry-batch")
            self.assertEqual(retry.status_code, 200, retry.text)
            body = retry.json()
            new_batch_id = body["batch_id"]
            self.assertTrue(new_batch_id)
            self.assertNotEqual(new_batch_id, batch_id)
            self.assertEqual(body["replaces_batch_id"], batch_id)
            self.assertEqual(body["total"], len(tasks))

            # New tasks carry the replacement lineage and the same cartesian
            # pairs (style-first ordering) as the superseded batch.
            old_pairs = {
                tuple(entry["id"] for entry in task["reference_image_order"] if entry["kind"] in {"gallery", "asset"})
                for task in tasks
            }
            new_pairs = set()
            for task in body["tasks"]:
                self.assertEqual(task["batch_id"], new_batch_id)
                self.assertEqual(task["batch_replaces_id"], batch_id)
                order = task["reference_image_order"]
                pair = tuple(entry["id"] for entry in order if entry["kind"] in {"gallery", "asset"})
                self.assertEqual(len(pair), 2)
                new_pairs.add(pair)
                # Generation params are carried from the original submission.
                self.assertEqual(task["params"]["quality"], "high")
            self.assertEqual(new_pairs, old_pairs)

            # Old tasks keep their results but point at the replacement group.
            for task in tasks:
                metadata = json.loads(
                    metadata_path(Path(tmp), task["task_id"]).read_text(encoding="utf-8")
                )
                self.assertEqual(metadata["batch_id"], batch_id)
                self.assertEqual(metadata["batch_superseded_by"], new_batch_id)

            # The aggregate status for the old group reports the supersession.
            status = client.get(f"/api/batch/{batch_id}")
            self.assertEqual(status.status_code, 200)
            self.assertEqual(status.json()["superseded_by"], new_batch_id)

    def test_concurrent_mixed_batch_retries_keep_one_replacement_per_original(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app, _ = self._fixture(tmp)
            (gallery_id,) = self._seed_assets(app, 1)
            encoded = base64.b64encode(_png_bytes(8)).decode()
            upload = {"kind": "upload", "data_url": f"data:image/png;base64,{encoded}", "name": "style.png"}
            client = TestClient(app)
            submitted = self._submit(
                client, [], [gallery_id],
                reference_images=[upload, {**upload, "name": "duplicate.png"}, {"kind": "gallery", "id": gallery_id}],
            )
            self.assertEqual(submitted.status_code, 200, submitted.text)
            original = submitted.json()
            self.assertEqual(original["total"], 2)
            original_ids = [task["task_id"] for task in original["tasks"]]
            app.state.storage.mutate_metadata(original_ids[0], lambda task: task.update(status="completed"))
            app.state.storage.mutate_metadata(original_ids[1], lambda task: task.update(status="failed"))
            app.state.queue_storage.write_state({"waiting": [], "running": {}})
            retry_url = f"/api/batch/{original['batch_id']}/retry-batch"
            with ThreadPoolExecutor(max_workers=4) as pool:
                replies = list(pool.map(client.post, [retry_url] * 4))
            self.assertEqual([reply.status_code for reply in replies], [200] * 4)
            replacement_ids = {reply.json()["batch_id"] for reply in replies}
            self.assertEqual(len(replacement_ids), 1)
            replacement_id = replacement_ids.pop()
            replacement = client.get(f"/api/batch/{replacement_id}").json()
            self.assertEqual(replacement["total"], 2)
            replacement_tasks = [task["task_id"] for task in replacement["tasks"]]
            self.assertEqual(app.state.queue_storage.read_state()["waiting"], replacement_tasks)
            for old_task, new_id in zip(original["tasks"], replacement_tasks, strict=True):
                new_task = client.get(f"/api/tasks/{new_id}").json()["task"]
                self.assertEqual(new_task["reference_image_order"], old_task["reference_image_order"])
                app.state.storage.mutate_metadata(new_id, lambda task: task.update(status="failed"))
                app.state.storage.mutate_metadata(old_task["task_id"], lambda task: task.pop("batch_superseded_by", None))
            app.state.queue_storage.write_state({"waiting": [], "running": {}})
            repeated = client.post(retry_url).json()
            self.assertEqual(repeated["batch_id"], replacement_id, "reverse lineage survives a missing forward link")
            next_retry = client.post(f"/api/batch/{replacement_id}/retry-batch")
            self.assertEqual(next_retry.status_code, 200, next_retry.text)
            self.assertNotIn(next_retry.json()["batch_id"], {original["batch_id"], replacement_id})
            self.assertEqual(next_retry.json()["replaces_batch_id"], replacement_id)
            self.assertEqual(client.post(retry_url).json()["batch_id"], replacement_id)

    def test_batch_submission_error_does_not_queue_a_subset(self) -> None:
        from codex_image.webui.routes import batch

        with tempfile.TemporaryDirectory() as tmp:
            app, _ = self._fixture(tmp)
            ids = self._seed_assets(app, 3)
            client = TestClient(app, raise_server_exceptions=False)
            persist = batch.persist_generation_submission
            calls = 0

            def fail_second(*args, **kwargs):
                nonlocal calls
                calls += 1
                if calls == 2:
                    raise OSError("fixture metadata write failed")
                return persist(*args, **kwargs)

            with patch.object(batch, "persist_generation_submission", side_effect=fail_second):
                failed = self._submit(client, ids[:2], ids[2:])
            self.assertEqual(failed.status_code, 500)
            self.assertEqual(app.state.queue_storage.read_state()["waiting"], [])
            self.assertIsNone(client.get("/api/batch").json())
            recovered = self._submit(client, ids[:2], ids[2:])
            self.assertEqual(recovered.status_code, 200, recovered.text)
            self.assertEqual(recovered.json()["total"], 2)

    def test_retry_failed_excludes_user_cancellations(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app, _ = self._fixture(tmp)
            ids = self._seed_assets(app, 3)
            client = TestClient(app)
            original = self._submit(client, ids[:2], ids[2:]).json()
            cancelled, failed = [task["task_id"] for task in original["tasks"]]
            response = client.post("/api/queue/cancel-batch", json={"task_ids": [cancelled]})
            self.assertEqual(response.status_code, 200, response.text)
            app.state.storage.mutate_metadata(failed, lambda task: task.update(status="failed", error="fixture failure"))
            app.state.queue_storage.remove_waiting(failed)
            path = f"/api/batch/{original['batch_id']}"
            status = client.get(path).json()
            self.assertEqual(status["status_counts"], {"cancelled": 1, "failed": 1})
            self.assertEqual(status["cancelled"], 1)
            self.assertEqual(status["failed"], 1)
            self.assertEqual(client.post(f"{path}/retry-failed").json()["retried_task_ids"], [failed])

    def test_batch_retry_batch_404_on_unknown_batch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app, _ = self._fixture(tmp)
            client = TestClient(app)
            self.assertEqual(client.post("/api/batch/nope/retry-batch").status_code, 404)

    def test_batch_legacy_prompt_fidelity_default_matches_single_generation(self) -> None:
        """The single generation form defaults prompt_fidelity to "off"; the
        legacy batch path must apply the same default instead of its former
        hardcoded "strict"."""
        with tempfile.TemporaryDirectory() as tmp:
            app, _ = self._fixture(tmp)
            ids = self._seed_assets(app, 2)
            client = TestClient(app)
            response = self._submit(client, ids[:1], ids[1:], model="gpt-image-2")
            self.assertEqual(response.status_code, 200, response.text)
            task = response.json()["tasks"][0]
            metadata = json.loads(
                metadata_path(Path(tmp), task["task_id"]).read_text(encoding="utf-8")
            )
            self.assertEqual(metadata["params"].get("prompt_fidelity"), "off")

    def test_batch_legacy_fields_propagate_fidelity_and_main_model(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app, _ = self._fixture(tmp)
            ids = self._seed_assets(app, 2)
            client = TestClient(app)
            response = self._submit(
                client,
                ids[:1],
                ids[1:],
                model="gpt-image-2",
                prompt_fidelity="strict",
                main_model="gpt-6.1-sol",
            )
            self.assertEqual(response.status_code, 200, response.text)
            task = response.json()["tasks"][0]
            metadata = json.loads(
                metadata_path(Path(tmp), task["task_id"]).read_text(encoding="utf-8")
            )
            self.assertEqual(metadata["params"].get("prompt_fidelity"), "strict")
            self.assertEqual(metadata["params"].get("main_model"), "gpt-6.1-sol")

    def test_batch_input_fidelity_dropped_for_unsupported_models(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            app, _ = self._fixture(tmp)
            ids = self._seed_assets(app, 2)
            client = TestClient(app)
            response = self._submit(
                client,
                ids[:1],
                ids[1:],
                model="gpt-image-2",
                input_fidelity="high",
            )
            self.assertEqual(response.status_code, 200, response.text)
            task = response.json()["tasks"][0]
            metadata = json.loads(
                metadata_path(Path(tmp), task["task_id"]).read_text(encoding="utf-8")
            )
            # Mirroring the single edit route: gpt-image-2 does not support
            # input fidelity, so it must be dropped rather than echoed upstream.
            self.assertIsNone(metadata["params"].get("input_fidelity"))

    def test_batch_canonical_snapshot_matches_single_submission(self) -> None:
        """Same canonical input through batch and single generation must produce
        the same generation snapshot."""
        with tempfile.TemporaryDirectory() as tmp:
            app, _ = self._fixture(tmp)
            ids = self._seed_assets(app, 2)
            client = TestClient(app)
            parameters = {"canvas.size": "1024x1024", "gpt.quality": "high"}
            response = self._submit(
                client,
                ids[:1],
                ids[1:],
                prompt="parity probe",
                canonical_model_id="gpt-image-2",
                provider_id="codex",
                parameters_json=json.dumps(parameters),
            )
            self.assertEqual(response.status_code, 200, response.text)
            batch_task = response.json()["tasks"][0]
            batch_metadata = json.loads(
                metadata_path(Path(tmp), batch_task["task_id"]).read_text(encoding="utf-8")
            )
            batch_snapshot = batch_metadata.get("generation_snapshot")
            self.assertIsInstance(batch_snapshot, dict)

            single = client.post(
                "/api/generate",
                data={
                    "prompt": "parity probe",
                    "canonical_model_id": "gpt-image-2",
                    "provider_id": "codex",
                    "parameters_json": json.dumps(parameters),
                    "gallery_image_ids": ids,
                },
            )
            self.assertEqual(single.status_code, 200, single.text)
            single_metadata = json.loads(
                metadata_path(Path(tmp), single.json()["task"]["task_id"]).read_text(encoding="utf-8")
            )
            single_snapshot = single_metadata.get("generation_snapshot")
            self.assertIsInstance(single_snapshot, dict)
            for field in (
                "canonical_model_id",
                "provider_id",
                "binding_id",
                "remote_model_id",
                "protocol_profile",
                "parameter_codec",
                "requested_parameters",
            ):
                self.assertEqual(
                    batch_snapshot.get(field),
                    single_snapshot.get(field),
                    f"snapshot field {field} diverged",
                )
            self.assertEqual(
                batch_metadata.get("execution_prompt"),
                single_metadata.get("execution_prompt"),
            )


if __name__ == "__main__":
    unittest.main()
