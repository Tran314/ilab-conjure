"""Upstream contract failures: accepted POSTs must never be silently retried.

Regression coverage for the failure-semantics audit: in-stream SSE errors,
HTTP 200 responses without image data or with error envelopes, malformed
success JSON and T8 success-without-data must surface as non-retryable upstream
errors with the HTTP status, request id and upstream message intact.
"""

from __future__ import annotations

import json
from collections import Counter
import ssl

import httpx

from tests.test_generation_failure_boundaries import GenerationFailureBoundaryTests


class UpstreamContractFailureTests(GenerationFailureBoundaryTests):
    def test_sse_error_event_is_non_retryable_and_correlated(self):
        """An in-stream SSE failure of an accepted generation must not resubmit."""
        for event in (
            {
                "type": "error",
                "response": {"id": "resp-evt-1"},
                "error": {"message": "moderation_blocked: content policy violation"},
            },
            {
                "type": "response.failed",
                "response": {
                    "id": "resp-failed-9",
                    "status": "failed",
                    "error": {"message": "internal upstream failure"},
                },
            },
        ):
            calls = Counter()

            def handler(request):
                calls[request.method] += 1
                return httpx.Response(
                    200,
                    content=f"data: {json.dumps(event)}\n\n".encode(),
                    headers={"Content-Type": "text/event-stream"},
                )

            with self.subTest(event=event["type"]), self.task(
                handler, profile="openai_responses", codec="gpt_openai_responses"
            ) as (app, _, task_id):
                first = self.run_queue(app, task_id)
                # A second queue pass must not resubmit the accepted POST.
                self.run_queue(app, task_id)
                self.assertEqual(first["status"], "failed")
                self.assertEqual(calls["POST"], 1)
                error = first["generation_error"]
                self.assertEqual(error["code"], "upstream_error")
                self.assertFalse(error["retryable"])
                self.assertEqual(error["upstream_status"], 200)
                expected_id = event["response"]["id"]
                self.assertEqual(error["upstream_request_id"], expected_id)
                upstream_message = error["upstream_message"] or ""
                self.assertTrue(
                    "moderation_blocked" in upstream_message or "internal upstream failure" in upstream_message,
                    upstream_message,
                )
                self.assertIn("Upstream detail:", error["message"])

    def test_openai_images_http200_without_image_data_is_a_contract_error(self):
        """HTTP 200 with empty data must not become asset_download_failed or retry."""
        for body, needle in (
            ({"data": []}, "completed without image data"),
            ({"error": {"message": "channel upstream rejected the prompt"}}, "upstream rejected the prompt"),
        ):
            calls = Counter()

            def handler(request):
                calls[request.method] += 1
                return httpx.Response(200, json=body, headers={"X-Request-Id": "req-contract-200"})

            with self.subTest(body=body), self.task(handler) as (app, _, task_id):
                first = self.run_queue(app, task_id)
                self.run_queue(app, task_id)
                self.assertEqual(first["status"], "failed")
                self.assertEqual(calls["POST"], 1)
                error = first["generation_error"]
                self.assertEqual(error["code"], "upstream_error")
                self.assertNotEqual(error["code"], "asset_download_failed")
                self.assertFalse(error["retryable"])
                self.assertEqual(error["upstream_status"], 200)
                self.assertEqual(error["upstream_request_id"], "req-contract-200")
                self.assertIn(needle, error["upstream_message"] or "")

    def test_openai_images_http200_malformed_json_is_a_contract_error(self):
        calls = Counter()

        def handler(request):
            calls[request.method] += 1
            return httpx.Response(200, content=b"not json at all", headers={"X-Request-Id": "req-bad-json"})

        with self.task(handler) as (app, _, task_id):
            first = self.run_queue(app, task_id)
            self.run_queue(app, task_id)
            self.assertEqual(first["status"], "failed")
            self.assertEqual(calls["POST"], 1)
            error = first["generation_error"]
            self.assertEqual(error["code"], "upstream_error")
            self.assertFalse(error["retryable"])
            self.assertEqual(error["upstream_status"], 200)
            self.assertEqual(error["upstream_request_id"], "req-bad-json")

    def test_t8_success_without_image_data_is_not_a_timeout(self):
        submit_calls = Counter()

        def handler(request):
            submit_calls[request.method] += 1
            if request.method == "POST":
                return httpx.Response(200, json={"task_id": "task-empty-success"})
            return httpx.Response(
                200,
                content=b'{"code":"success","data":{"status":"SUCCESS","data":{}}}',
                headers={"X-Request-Id": "t8-empty-success"},
            )

        with self.task(handler, profile="t8_images", codec="gemini_t8_images") as (app, _, task_id):
            first = self.run_queue(app, task_id)
            self.run_queue(app, task_id)
            self.assertEqual(first["status"], "failed")
            # No resubmission of the accepted POST.
            self.assertEqual(submit_calls["POST"], 1)
            error = first["generation_error"]
            self.assertEqual(error["code"], "upstream_error")
            self.assertNotEqual(error["code"], "request_timeout")
            self.assertFalse(error["retryable"])
            self.assertEqual(error["upstream_status"], 200)
            self.assertEqual(error["upstream_request_id"], "t8-empty-success")
            self.assertIn("without image data", error["upstream_message"] or "")


class TransportDetailUnificationTests(GenerationFailureBoundaryTests):
    def test_transport_failure_detail_reaches_generation_error_message(self):
        """Queue-converted transport errors carry the same Detail as provider-boundary ones."""
        from codex_image.generation.errors import provider_error_from_exception
        from codex_image.http_connection import HTTPTransportFailure
        from codex_image.providers.error_diagnostics import provider_transport_error

        def synthetic_transport_error() -> HTTPTransportFailure:
            inner = ssl.SSLCertVerificationError("certificate verify failed: self-signed certificate")
            inner.reason = "SELF_SIGNED_CERT_IN_CHAIN"
            inner.verify_code = 19
            return HTTPTransportFailure(
                phase="connect",
                hostname="relay.example",
                route="direct",
                attempts=1,
                error=inner,
            )

        queue_error = provider_error_from_exception(
            synthetic_transport_error(),
            provider_id="relay",
            canonical_model_id="gpt-image-2",
            protocol_profile="openai_images",
        )
        self.assertIn("Detail:", queue_error.detail.message)
        self.assertIn("TLS_CERTIFICATE_VERIFY_FAILED", queue_error.detail.message)
        self.assertIn("tls_reason=SELF_SIGNED_CERT_IN_CHAIN", queue_error.detail.message)

        # The provider boundary conversion must not append the same Detail twice.
        from tests.test_gemini_image_protocols import _plan

        plan = _plan(
            profile="gemini_generate_content",
            codec="gemini_generate_content_image",
            base_url="https://generativelanguage.example/v1beta",
        )
        boundary_error = provider_transport_error(plan, synthetic_transport_error())
        occurrences = boundary_error.detail.message.count("Detail:")
        self.assertEqual(occurrences, 1, boundary_error.detail.message)
        self.assertIn("TLS_CERTIFICATE_VERIFY_FAILED", boundary_error.detail.message)
