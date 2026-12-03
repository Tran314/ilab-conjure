from __future__ import annotations

import asyncio
import base64
from contextlib import chdir, contextmanager
from dataclasses import dataclass
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Condition, Event
import time
import unittest

from fastapi.testclient import TestClient
from PIL import Image

from codex_image.webui.app import create_app
from codex_image.webui.network_egress import NetworkEgressSettings
from codex_image.webui.provider_settings import ApiSettings
from codex_image.webui.settings_store import AuthSettings
from tests.test_webui_cancellable_transport import _running_server


@dataclass(frozen=True)
class EditRequest:
    path: str
    fields: dict[str, str]
    files: tuple[tuple[str, str, str, bytes], ...]


def _png(color: str) -> bytes:
    image = BytesIO()
    Image.new("RGB", (8, 8), color).save(image, format="PNG")
    return image.getvalue()


_SUCCESS = json.dumps({"data": [{"b64_json": base64.b64encode(_png("white")).decode()}]}).encode()
_DEFAULT_PARAMETERS = {"canvas.size": "1024x1024", "gpt.quality": "medium", "output.format": "png", "output.count": 1}


@contextmanager
def _provider(respond):
    requests: list[EditRequest] = []
    changed = Condition()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers["Content-Length"]))
            mime = BytesParser(policy=policy.default).parsebytes(
                f"Content-Type: {self.headers['Content-Type']}\r\n\r\n".encode() + body,
            )
            fields = {}
            files = []
            for part in mime.iter_parts():
                name = part.get_param("name", header="content-disposition")
                value = part.get_payload(decode=True)
                if filename := part.get_filename():
                    files.append((name, filename, part.get_content_type(), value))
                else:
                    fields[name] = value.decode()
            edit = EditRequest(self.path, fields, tuple(files))
            with changed:
                requests.append(edit)
                changed.notify_all()
            result = respond(edit)
            if result is None:
                return
            status, body = result
            self.send_response(status)
            if status == 524:
                self.send_header("Retry-After", "120")
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    def wait_for_requests(count: int, timeout: float = 3) -> bool:
        with changed:
            return changed.wait_for(lambda: len(requests) >= count, timeout)

    with _running_server(Handler) as server:
        yield f"http://127.0.0.1:{server.server_port}", requests, wait_for_requests


@contextmanager
def _app(url: str, *, live: bool = False, two_providers: bool = False):
    with TemporaryDirectory() as tmp, chdir(tmp):
        root = Path(tmp)
        AuthSettings(root / "auth.json").write_source("api")
        settings = ApiSettings(root / "api.json")
        if two_providers:
            settings.write({"providers": [
                {"id": name, "name": name, "base_url": f"{url}/{name}/v1", "api_key": "fixture-key",
                 "image_model": "gpt-image-2", "api_mode": "images", "images_concurrency": 2}
                for name in ("fixture", "other")
            ], "active_provider_id": "fixture"})
        else:
            settings.write({"base_url": f"{url}/v1", "api_key": "fixture-key", "image_model": "gpt-image-2",
                            "api_mode": "images", "images_concurrency": 2})
        NetworkEgressSettings(root / "network.json").write({"mode": "direct", "image_request_retry_count": 2})
        app = create_app(
            output_root=root / "tasks", auth_settings_path=root / "auth.json",
            api_settings_path=root / "api.json", network_egress_settings_path=root / "network.json",
            auth_checker=lambda: True, auto_start_queue=live, auto_retry=True,
        )
        with TestClient(app) as client:
            yield app, client, settings


class BatchRuntimeTests(unittest.TestCase):
    def _gallery(self, app, *colors: str) -> list[str]:
        return [app.state.gallery_storage.create_item(
            name=color, category="product", filename=f"{color}.png", data=_png(color), content_type="image/png",
        )["id"] for color in colors]

    def _generation_fields(self, prompt: str, count: int = 1, provider: str = "default") -> dict[str, str]:
        return {"prompt": prompt, "prompt_for_model": prompt, "prompt_fidelity": "strict",
                "canonical_model_id": "gpt-image-2", "provider_id": provider,
                "parameters_json": json.dumps({**_DEFAULT_PARAMETERS, "output.count": count})}

    def _submit_regular(self, client, prompt: str, gallery_ids: list[str], **kwargs) -> str:
        response = client.post("/api/generate", data={
            **self._generation_fields(prompt, **kwargs), "gallery_image_ids": gallery_ids,
            "reference_image_order": json.dumps([{"kind": "gallery", "id": id_} for id_ in gallery_ids]),
        })
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["task"]["task_id"]

    def _submit_batch(self, client, prompt: str, style_ids: list[str], template_ids: list[str], **kwargs) -> dict:
        response = client.post("/api/batch-generate", json={
            **self._generation_fields(prompt, **kwargs),
            "reference_images": [{"kind": "gallery", "id": id_} for id_ in style_ids],
            "template_images": [{"kind": "gallery", "id": id_} for id_ in template_ids],
        })
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def _task(self, client, task_id: str) -> dict:
        return client.get(f"/api/tasks/{task_id}").json()["task"]

    def _wait_task(self, client, task_id: str, *statuses: str) -> dict:
        deadline = time.monotonic() + 4
        while True:
            task = self._task(client, task_id)
            if task["status"] in statuses:
                return task
            if time.monotonic() >= deadline:
                self.fail(f"Task remained {task['status']}, expected {statuses}")
            time.sleep(0.01)

    def test_batch_combination_matches_regular_multipart_and_output_count(self) -> None:
        with _provider(lambda _request: (200, _SUCCESS)) as (url, requests, _), _app(url) as (app, client, _):
            style, template = self._gallery(app, "red", "blue")
            task_id = self._submit_regular(client, "match this style", [style, template], count=2)
            run = app.state.queue_manager.run_available_once
            asyncio.run(run())
            regular = list(requests)
            batch = self._submit_batch(client, "match this style", [style], [template], count=2)
            asyncio.run(run())
            self.assertEqual(len(regular), 2)
            self.assertEqual(requests[2:], regular)
            self.assertEqual({edit.path for edit in regular}, {"/v1/images/edits"})
            for edit in regular:
                self.assertEqual({key: edit.fields[key] for key in ("model", "size", "quality", "output_format", "n")}, {
                    "model": "gpt-image-2", "size": "1024x1024", "quality": "medium", "output_format": "png", "n": "1",
                })
                self.assertIn("match this style", edit.fields["prompt"])
                self.assertEqual([(name, mime, data) for name, _, mime, data in edit.files], [
                    ("image", "image/png", _png("red")), ("image", "image/png", _png("blue")),
                ])
            for id_ in (task_id, batch["tasks"][0]["task_id"]):
                task = self._task(client, id_)
                self.assertEqual(task["status"], "completed")
                self.assertEqual(len(task["outputs"]), 2)

    def test_batch_activates_its_provider_when_another_provider_is_waiting(self) -> None:
        with _provider(lambda _request: (200, _SUCCESS)) as (url, requests, _), _app(url, two_providers=True) as (app, client, _):
            style, first, second = self._gallery(app, "red", "blue", "green")
            task_id = self._submit_regular(client, "regular", [style, first], provider="fixture")
            batch = self._submit_batch(client, "batch", [style], [first, second], provider="other")
            asyncio.run(app.state.queue_manager.run_available_once())
            self.assertEqual(sorted(edit.path for edit in requests), [
                "/fixture/v1/images/edits", "/other/v1/images/edits", "/other/v1/images/edits",
            ])
            self.assertEqual(self._task(client, task_id)["status"], "completed")
            for task in batch["tasks"]:
                self.assertEqual(self._task(client, task["task_id"])["status"], "completed")

    def test_config_limit_decrease_waits_for_existing_single_and_batch_requests(self) -> None:
        release_prime = Event()
        release_old = Event()

        def respond(edit):
            prompt = edit.fields["prompt"]
            if "prime regular" in prompt:
                release_prime.wait(5)
            if "old regular" in prompt:
                release_old.wait(5)
            return 200, _SUCCESS

        with _provider(respond) as (url, requests, wait), _app(url, live=True) as (app, client, settings):
            style, first, second = self._gallery(app, "red", "blue", "green")
            try:
                prime = self._submit_regular(client, "prime regular", [style, first])
                self.assertTrue(wait(1))
                old = self._submit_regular(client, "old regular", [style, second])
                self.assertTrue(wait(2), "the provider limit of two must allow simultaneous regular calls")
                settings.write({"images_concurrency": 1})
                batch = self._submit_batch(client, "new batch", [style], [first, second])
                final = self._submit_regular(client, "new regular", [style, first])
                later_batch = self._submit_batch(client, "later batch", [style], [second])
                release_prime.set()
                self._wait_task(client, prime, "completed")
                self.assertFalse(wait(3, 0.4), "the new batch sent a POST before old active work drained to the new limit")
                release_old.set()
                ids = [task["task_id"] for group in (batch, later_batch) for task in group["tasks"]]
                for task_id in (old, final, *ids):
                    self._wait_task(client, task_id, "completed")
                self.assertEqual(len(requests), 6)
            finally:
                release_prime.set()
                release_old.set()

    def test_batch_network_outcomes_keep_successes_and_only_retry_failed_slots(self) -> None:
        attempts: dict[bytes, int] = {}
        statuses = {_png("blue"): 504, _png("green"): 524, _png("black"): None}

        def respond(edit):
            template = edit.files[-1][-1]
            attempt = attempts[template] = attempts.get(template, 0) + 1
            if attempt != 2:
                return 200, _SUCCESS
            status = statuses[template]
            return (status, b'{"retryable":true,"retry_after":120}') if status is not None else None

        with _provider(respond) as (url, requests, _), _app(url, live=True) as (app, client, _):
            style, *templates = self._gallery(app, "red", "blue", "green", "black")
            app.state.api_settings.write({"images_concurrency": 1})
            batch = self._submit_batch(client, "batch with remote failures", [style], templates, count=2)
            ids = [task["task_id"] for task in batch["tasks"]]
            before = [self._wait_task(client, id_, "partial_failed") for id_ in ids]
            for task, reason in zip(before, ("HTTP 504", "HTTP 524", "RemoteProtocolError"), strict=True):
                self.assertEqual(task["attempts"], 1)
                self.assertIn(reason, task["last_error"])
                self.assertEqual([output["status"] for output in task["outputs"]], ["completed", "failed"])
            self.assertEqual(len(requests), 6)
            retried = client.post(f"/api/batch/{batch['batch_id']}/retry-failed")
            self.assertEqual(retried.status_code, 200, retried.text)
            self.assertCountEqual(retried.json()["retried_task_ids"], ids)
            for task_id, previous in zip(ids, before, strict=True):
                after = self._wait_task(client, task_id, "completed")
                self.assertEqual(after["outputs"][0]["url"], previous["outputs"][0]["url"])
            self.assertEqual(attempts, {key: 3 for key in statuses})

    def test_batch_does_not_retry_slots_rejected_as_invalid(self) -> None:
        with _provider(lambda _request: (400, b'{"error":"invalid_value"}')) as (url, requests, _), _app(url) as (app, client, _):
            style, template = self._gallery(app, "red", "blue")
            batch = self._submit_batch(client, "invalid input", [style], [template])
            run = app.state.queue_manager.run_available_once
            with self.assertRaisesRegex(RuntimeError, "invalid_value"):
                asyncio.run(run())
            retried = client.post(f"/api/batch/{batch['batch_id']}/retry-failed")
            self.assertEqual(retried.status_code, 200, retried.text)
            self.assertEqual(retried.json()["retried_task_ids"], [])
            asyncio.run(run())
            self.assertEqual(len(requests), 1)
            self.assertEqual(self._task(client, batch["tasks"][0]["task_id"])["status"], "failed")

    def test_worker_shutdown_does_not_automatically_repeat_an_accepted_post(self) -> None:
        release = Event()
        batch_posts = 0

        def respond(edit):
            nonlocal batch_posts
            if "interrupted batch" in edit.fields["prompt"]:
                batch_posts += 1
                if batch_posts == 2:
                    release.wait(5)
                    return None
            return 200, _SUCCESS

        with _provider(respond) as (url, requests, wait), _app(url) as (app, client, settings):
            style, template = self._gallery(app, "red", "blue")
            settings.write({"images_concurrency": 1})
            batch = self._submit_batch(client, "interrupted batch", [style], [template], count=2)
            task_id = batch["tasks"][0]["task_id"]
            waiting_id = self._submit_regular(client, "unstarted regular", [style, template])
            run = app.state.queue_manager.run_available_once

            async def stop_worker():
                worker = asyncio.create_task(run())
                try:
                    self.assertTrue(await asyncio.to_thread(wait, 2))
                finally:
                    worker.cancel()
                    with self.assertRaises(asyncio.CancelledError):
                        await worker

            try:
                asyncio.run(stop_worker())
            finally:
                release.set()
            task = self._task(client, task_id)
            self.assertEqual([output["status"] for output in task["outputs"]], ["completed", "failed"])
            self.assertIn("may still complete", task["last_error"])
            self.assertEqual(app.state.queue_storage.read_state()["waiting"], [waiting_id])
            asyncio.run(run())
            self.assertEqual(self._task(client, waiting_id)["status"], "completed")
            self.assertEqual(len(requests), 3)
            self.assertEqual(batch_posts, 2)
