"""End-to-end batch cartesian proof: real uvicorn fixture + queue workers.

Submits a 2x2 style x template batch against the provider fixture (live
uvicorn server so the mock provider endpoints are genuinely reachable), then
waits for all four cartesian tasks to complete and verifies the style-first
reference ordering plus the batch status aggregation contract.
"""

from __future__ import annotations

import importlib.util
import json
import multiprocessing
import socket
import tempfile
import time
import unittest
import urllib.request
from io import BytesIO
from pathlib import Path

import uvicorn
from PIL import Image

SCRIPT_PATH = Path(__file__).parents[1] / "scripts" / "run-webui-provider-fixture.py"


def _fixture_module():
    spec = importlib.util.spec_from_file_location("imagegen_provider_fixture", SCRIPT_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError("could not load provider fixture script")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _png_bytes(seed: int) -> bytes:
    image = Image.new("RGB", (32, 24), ((seed * 40) % 255, 100, 160))
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _serve(root: str, port: int) -> None:
    module = _fixture_module()
    app, _ = module.build_fixture_app(Path(root), host="127.0.0.1", port=port, auto_start_queue=True)
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


def _request(method: str, url: str, payload: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read().decode("utf-8") or "{}")


class BatchCartesianEndToEndTests(unittest.TestCase):
    def test_batch_2x2_produces_four_completed_cartesian_tasks(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            port = _free_port()
            server = multiprocessing.Process(target=_serve, args=(temporary, port), daemon=True)
            server.start()
            base = f"http://127.0.0.1:{port}"
            try:
                deadline = time.time() + 30
                while time.time() < deadline:
                    try:
                        status, _ = _request("GET", f"{base}/api/health")
                        if status == 200:
                            break
                    except (ConnectionError, OSError):
                        time.sleep(0.25)
                else:
                    self.fail("fixture server did not come up")

                # Seed four gallery-independent reference assets through the
                # app's own storage over the HTTP surface: upload them as
                # reference images on a throwaway submission is heavier than
                # needed — reference assets are content-addressed, so a single
                # /api/generate per image is unnecessary. Instead the batch
                # route reads the same reference asset storage the server
                # process owns, so assets must exist server-side: the fixture
                # exposes no direct asset-upload API beyond submissions, hence
                # we create assets via the gallery upload endpoint.
                asset_ids: list[str] = []
                for index, name in enumerate(["style_a.png", "style_b.png", "tpl_c.png", "tpl_d.png"]):
                    boundary = f"batchboundary{index}"
                    parts = (
                        f"--{boundary}\r\n"
                        f'Content-Disposition: form-data; name="name"\r\n\r\n{name[:-4]}\r\n'
                        f"--{boundary}\r\n"
                        f'Content-Disposition: form-data; name="category"\r\n\r\nproduct\r\n'
                        f"--{boundary}\r\n"
                        f'Content-Disposition: form-data; name="image"; filename="{name}"\r\n'
                        "Content-Type: image/png\r\n\r\n"
                    ).encode() + _png_bytes(index + 1) + f"\r\n--{boundary}--\r\n".encode()
                    request = urllib.request.Request(
                        f"{base}/api/gallery",
                        data=parts,
                        method="POST",
                        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
                    )
                    try:
                        with urllib.request.urlopen(request, timeout=30) as response:
                            payload = json.loads(response.read().decode("utf-8"))
                    except urllib.error.HTTPError as error:
                        self.fail(f"gallery upload failed: {error.read().decode()[:400]}")
                    item = payload.get("item") or {}
                    asset_ids.append(str(item.get("id") or ""))
                if not all(asset_ids):
                    self.fail(f"gallery upload did not yield item ids: {asset_ids}")

                submit_status, submitted = _request(
                    "POST",
                    f"{base}/api/batch-generate",
                    {
                        "reference_images": [{"kind": "gallery", "id": image_id} for image_id in asset_ids[:2]],
                        "template_images": [{"kind": "gallery", "id": image_id} for image_id in asset_ids[2:]],
                        "prompt": "cartesian batch e2e",
                        "ui_language": "zh-CN",
                        "canonical_model_id": "gpt-image-2",
                        "provider_id": "mega-relay",
                        "binding_id": "mega-gpt",
                        "parameters_json": json.dumps({
                            "canvas.size": "1024x1024",
                            "output.count": 1,
                            "output.format": "png",
                            "gpt.quality": "low",
                            "gpt.background": "auto",
                            "gpt.moderation": "auto",
                        }),
                    },
                )
                self.assertEqual(submit_status, 200, json.dumps(submitted)[:600])
                self.assertEqual(submitted["total"], 4)
                batch_id = submitted["batch_id"]

                final = None
                deadline = time.time() + 60
                while time.time() < deadline:
                    status, current = _request("GET", f"{base}/api/batch/{batch_id}")
                    self.assertEqual(status, 200)
                    if current["running"] == 0 and current["queued"] == 0:
                        final = current
                        break
                    time.sleep(1)
                self.assertIsNotNone(final, f"batch did not finish: {json.dumps(current)[:600]}")
                self.assertEqual(final["total"], 4)
                self.assertEqual(final["completed"], 4, json.dumps(final)[:1200])
                self.assertEqual(final["failed"], 0)

                style_ids = set(asset_ids[:2])
                template_ids = set(asset_ids[2:])
                seen_pairs = set()
                for entry in final["tasks"]:
                    task_status, task_body = _request("GET", f"{base}/api/tasks/{entry['task_id']}")
                    self.assertEqual(task_status, 200)
                    metadata = task_body["task"]
                    self.assertEqual(metadata["status"], "completed")
                    self.assertEqual(metadata["generated_count"], 1)
                    order = metadata.get("reference_image_order") or []
                    pair = tuple(item["id"] for item in order if item.get("kind") == "gallery")
                    self.assertEqual(len(pair), 2)
                    self.assertIn(pair[0], style_ids, "style asset must be first reference")
                    self.assertIn(pair[1], template_ids, "template asset must be second reference")
                    seen_pairs.add(pair)
                self.assertEqual(len(seen_pairs), 4, "every style x template combination exactly once")

                _, records_body = _request("GET", f"{base}/fixture/requests")
                generation_calls = [
                    record for record in records_body["requests"]
                    if record["path"] in {
                        "/mock/openai/v1/images/generations",
                        "/mock/openai/v1/images/edits",
                    }
                ]
                self.assertEqual(
                    len(generation_calls), 4,
                    json.dumps(records_body["requests"])[:800],
                )
            finally:
                server.terminate()
                server.join(timeout=10)


if __name__ == "__main__":
    unittest.main()
