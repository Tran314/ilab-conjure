from __future__ import annotations

import base64
import tempfile
import unittest
from io import BytesIO
from pathlib import Path

from fastapi import HTTPException
from PIL import Image


def _decode_data_url(data_url: str) -> tuple[str, bytes]:
    header, encoded = data_url.split(",", 1)
    return header, base64.b64decode(encoded)


def _jpeg_bytes() -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (8, 8), (240, 80, 40)).save(buffer, format="JPEG")
    return buffer.getvalue()


def _mpo_bytes() -> bytes:
    buffer = BytesIO()
    first = Image.new("RGB", (8, 8), (240, 80, 40))
    second = Image.new("RGB", (8, 8), (40, 120, 240))
    try:
        first.save(buffer, format="MPO", save_all=True, append_images=[second])
    except (OSError, KeyError, ValueError) as exc:
        raise unittest.SkipTest(f"Pillow cannot write MPO fixtures: {exc}") from exc
    return buffer.getvalue()


class WebUIExecutorInputTests(unittest.TestCase):
    def test_file_to_data_url_converts_mpo_reference_images_to_png(self) -> None:
        from codex_image.webui.plan_executor import file_to_data_url as _file_to_data_url

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "reference.mpo"
            path.write_bytes(_mpo_bytes())

            data_url = _file_to_data_url(path, mime_type="image/mpo")

        header, payload = _decode_data_url(data_url)
        self.assertEqual(header, "data:image/png;base64")
        with Image.open(BytesIO(payload)) as converted:
            self.assertEqual(converted.format, "PNG")
            self.assertEqual(converted.size, (8, 8))

    def test_file_to_data_url_uses_actual_supported_image_type_when_declared_type_is_wrong(self) -> None:
        from codex_image.webui.plan_executor import file_to_data_url as _file_to_data_url

        jpeg_data = _jpeg_bytes()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "reference.mpo"
            path.write_bytes(jpeg_data)

            data_url = _file_to_data_url(path, mime_type="image/mpo")

        header, payload = _decode_data_url(data_url)
        self.assertEqual(header, "data:image/jpeg;base64")
        self.assertEqual(payload, jpeg_data)

    def test_file_to_data_url_rejects_undecodable_unsupported_images(self) -> None:
        from codex_image.webui.plan_executor import file_to_data_url as _file_to_data_url

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "broken.heic"
            path.write_bytes(b"not an image")

            with self.assertRaises(HTTPException) as caught:
                _file_to_data_url(path, mime_type="image/heic")

        self.assertEqual(caught.exception.status_code, 400)
        self.assertEqual(caught.exception.detail, "Unsupported image type: could not decode image")

    def test_file_to_data_url_cache_evicts_oldest_within_byte_budget_and_skips_oversized(self) -> None:
        # The memoized reference bytes are multi-megabyte base64 strings: the
        # budget must be byte-based with single-entry eviction, and an entry
        # larger than the whole budget must never be stored at all.
        import codex_image.webui.plan_executor as plan_executor

        original_budget = plan_executor._DATA_URL_CACHE_BYTE_BUDGET
        original_cache = dict(plan_executor._data_url_cache)
        original_bytes = plan_executor._data_url_cache_bytes
        try:
            plan_executor._data_url_cache.clear()
            plan_executor._data_url_cache_bytes = 0
            with tempfile.TemporaryDirectory() as tmp:
                paths = []
                for index in range(4):
                    path = Path(tmp) / f"reference-{index}.png"
                    path.write_bytes(_jpeg_bytes() * 8)
                    paths.append(path)
                encoded_size = len(plan_executor.file_to_data_url(paths[0], mime_type="image/png"))
                plan_executor._data_url_cache.clear()
                plan_executor._data_url_cache_bytes = 0
                plan_executor._DATA_URL_CACHE_BYTE_BUDGET = encoded_size * 2 + 1

                for path in paths:
                    plan_executor.file_to_data_url(path, mime_type="image/png")
                self.assertLessEqual(plan_executor._data_url_cache_bytes, encoded_size * 2 + 1)
                self.assertEqual(len(plan_executor._data_url_cache), 2)
                self.assertIn(str(paths[-1]), plan_executor._data_url_cache)
                self.assertNotIn(str(paths[0]), plan_executor._data_url_cache)

                repeated = plan_executor.file_to_data_url(paths[-1], mime_type="image/png")
                self.assertIs(repeated, plan_executor._data_url_cache[str(paths[-1])][2])

                plan_executor._DATA_URL_CACHE_BYTE_BUDGET = encoded_size - 1
                plan_executor._data_url_cache.clear()
                plan_executor._data_url_cache_bytes = 0
                plan_executor.file_to_data_url(paths[0], mime_type="image/png")
                self.assertEqual(plan_executor._data_url_cache, {})
                self.assertEqual(plan_executor._data_url_cache_bytes, 0)
        finally:
            plan_executor._DATA_URL_CACHE_BYTE_BUDGET = original_budget
            plan_executor._data_url_cache.clear()
            plan_executor._data_url_cache.update(original_cache)
            plan_executor._data_url_cache_bytes = original_bytes


if __name__ == "__main__":
    unittest.main()
