import os
import shutil
import socket
import ssl
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

import certifi

from codex_image.http import https_ssl_context as _https_ssl_context
from codex_image.http_connection import HTTPTransportFailure
from codex_image.httpx_transport import HttpxTransport


class HTTPSTrustTests(TestCase):
    def tearDown(self):
        _https_ssl_context.cache_clear()

    def test_default_context_verifies_certificates_and_hostnames(self):
        _https_ssl_context.cache_clear()
        with patch.dict(os.environ, {}, clear=True):
            context = _https_ssl_context()
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)
        self.assertGreater(context.cert_store_stats()["x509_ca"], 0)

    def test_explicit_ca_file_is_still_honored(self):
        _https_ssl_context.cache_clear()
        with patch.dict(os.environ, {"SSL_CERT_FILE": certifi.where()}, clear=True), \
                patch("ssl.create_default_context", wraps=ssl.create_default_context) as create:
            context = _https_ssl_context()
        create.assert_called_once_with()
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)

    def test_local_tls_rejects_untrusted_and_wrong_hostname_but_accepts_explicit_ca(self):
        with TemporaryDirectory() as directory:
            cert, key = Path(directory) / "cert.pem", Path(directory) / "key.pem"
            subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                            "-keyout", str(key), "-out", str(cert), "-days", "1",
                            "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost"],
                           check=True, capture_output=True)
            server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            server_context.load_cert_chain(cert, key)
            with socket.socket() as listener:
                listener.bind(("127.0.0.1", 0))
                listener.listen()
                listener.settimeout(10)

                def serve():
                    for _ in range(3):
                        connection, _ = listener.accept()
                        try:
                            with server_context.wrap_socket(connection, server_side=True):
                                pass
                        except ssl.SSLError:
                            connection.close()

                thread = threading.Thread(target=serve, daemon=True)
                thread.start()
                for ca, hostname, succeeds in ((None, "localhost", False),
                                               (str(cert), "localhost", True),
                                               (str(cert), "wrong.invalid", False)):
                    _https_ssl_context.cache_clear()
                    with patch.dict(os.environ, {"SSL_CERT_FILE": ca} if ca else {}, clear=True):
                        context = _https_ssl_context()
                    with socket.create_connection(listener.getsockname(), timeout=5) as connection:
                        if succeeds:
                            with context.wrap_socket(connection, server_hostname=hostname):
                                pass
                        else:
                            with self.assertRaises(ssl.SSLCertVerificationError):
                                context.wrap_socket(connection, server_hostname=hostname)
                thread.join(timeout=10)
                self.assertFalse(thread.is_alive())

    @skipUnless(shutil.which("openssl"), "TLS fixture requires openssl")
    def test_httpx_direct_and_system_honor_ca_overrides_and_check_the_hostname(self):
        class Origin(BaseHTTPRequestHandler):
            def do_HEAD(self):
                self.send_response(204)
                self.end_headers()

            def log_message(self, *_args):
                pass

        with TemporaryDirectory() as directory:
            root = Path(directory)
            ca = root / "ca.pem"
            key = root / "key.pem"
            subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                            "-keyout", str(key), "-out", str(ca), "-days", "1", "-subj", "/CN=localhost",
                            "-addext", "subjectAltName=DNS:localhost"], capture_output=True, check=True, timeout=10)
            cert_hash = subprocess.check_output(["openssl", "x509", "-in", str(ca), "-subject_hash", "-noout"],
                                               text=True, timeout=10).strip()
            capath = root / "capath"
            capath.mkdir()
            shutil.copyfile(ca, capath / f"{cert_hash}.0")
            server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            server_context.load_cert_chain(ca, key)
            with ThreadingHTTPServer(("127.0.0.1", 0), Origin) as server:
                server.socket = server_context.wrap_socket(server.socket, server_side=True)
                thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
                thread.start()
                url = f"https://localhost:{server.server_port}/"
                wrong = f"https://127.0.0.1:{server.server_port}/"
                try:
                    for proxy_map in ({}, None):
                        transport = HttpxTransport(timeout=3, proxy_map=proxy_map)
                        for override in ({"SSL_CERT_FILE": str(ca)}, {"SSL_CERT_DIR": str(capath)}):
                            with self.subTest(proxy_map=proxy_map, override=tuple(override)), patch.dict(
                                os.environ, {"NO_PROXY": "*", **override}, clear=True,
                            ):
                                self.assertEqual(transport.request(method="HEAD", url=url, headers={}, body=b"").status, 204)
                                with self.assertRaisesRegex(HTTPTransportFailure, r"TLS_CERTIFICATE_VERIFY_FAILED.*verify_code=64"):
                                    transport.request(method="HEAD", url=wrong, headers={}, body=b"")
                        with patch.dict(os.environ, {"NO_PROXY": "*"}, clear=True), self.assertRaisesRegex(
                            HTTPTransportFailure, r"TLS_CERTIFICATE_VERIFY_FAILED.*verify_code=18",
                        ):
                            transport.request(method="HEAD", url=url, headers={}, body=b"")
                finally:
                    server.shutdown()
                    thread.join(3)
