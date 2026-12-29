"""A mock storefront: a real HTTP(S) server on localhost, so network failures are real failures.

Faults are chosen per job through a control endpoint. DNS, TCP and TLS faults need no pretending:
they use an unresolvable `.invalid` name, a TEST-NET address that never answers, and a listener
with a certificate the client must reject."""

from __future__ import annotations

import contextlib
import json
import ssl
import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import ip_address
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import httpx
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

DNS_FAIL_URL = "https://storefront-{market}.inkwell.invalid"
TCP_FAIL_URL = "http://192.0.2.10:8443"  # TEST-NET-1, reserved for documentation: nothing answers

BODIES = {
    429: '{"error":"rate limit exceeded for publisher inkwell"}',
    500: '{"error":"internal server error"}',
    502: "<html><title>502 Bad Gateway</title></html>",
    503: '{"error":"service unavailable, try later"}',
    504: '{"error":"gateway timeout waiting for catalogue service"}',
}


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: StorefrontHTTPServer

    def log_message(self, *_: Any) -> None:  # keep test output quiet
        return

    def _reply(self, status: int, body: str = '{"ok":true}', headers: dict[str, str] | None = None) -> None:
        raw = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def _body(self) -> dict[str, Any]:
        return json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")

    def _fault(self, job: str, market: str) -> int | None:
        with self.server.lock:
            rule = self.server.rules.get(f"{job}/{market}") or self.server.rules.get(f"*/{market}")
            if not rule or rule["times"] == 0:
                return None
            rule["times"] -= 1  # negative means forever
            return rule["status"]

    def do_GET(self) -> None:
        if self.path == "/health":
            return self._reply(200)
        parts = self.path.strip("/").split("/")
        if parts[0] == "status" and len(parts) == 3:
            status = self._fault(parts[1], parts[2])
            return self._reply(status or 200, BODIES.get(status or 200, '{"ok":true}'))
        return self._reply(404, '{"error":"not found"}')

    def do_POST(self) -> None:
        rule = self._body()
        with self.server.lock:
            if rule.get("status"):
                self.server.rules[rule["target"]] = {"status": rule["status"], "times": rule["times"]}
            else:
                self.server.rules.pop(rule["target"], None)
        self._reply(200)

    def do_PUT(self) -> None:
        listing = self._body()
        _, job, market = self.path.strip("/").split("/")
        status = self._fault(job, market)
        if status:
            headers = {"Retry-After": "30"} if status == 429 else {}
            return self._reply(status, BODIES[status], headers)
        with self.server.lock:
            self.server.listings[f"{job}/{market}"] = listing
        return self._reply(201)


class StorefrontHTTPServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address: tuple[str, int]) -> None:
        super().__init__(address, _Handler)
        self.lock = threading.Lock()
        self.rules: dict[str, dict[str, int]] = {}
        self.listings: dict[str, dict[str, Any]] = {}

    def handle_error(self, *_: Any) -> None:  # rejected TLS handshakes are expected here
        return


def _write_cert(folder: Path, variant: str) -> tuple[Path, Path]:
    """Create a throwaway key and a certificate that a correct client rejects."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"{variant.replace('_', '-')}.storefront.test")])
    now = datetime.now(UTC)
    until = now - timedelta(days=2) if variant == "expired" else now + timedelta(days=30)
    san: x509.GeneralName = x509.IPAddress(ip_address("127.0.0.1"))
    if variant == "wrong_host":
        san = x509.DNSName("old-storefront.test")
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=90))
        .not_valid_after(until)
        .add_extension(x509.SubjectAlternativeName([san]), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .sign(key, hashes.SHA256())
    )
    cert_path, key_path = folder / f"{variant}.crt", folder / f"{variant}.key"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return cert_path, key_path


class Storefront:
    """Handle to a storefront: `url`, bad-TLS urls, and a client-side trust context."""

    def __init__(self, url: str, tls_urls: dict[str, str] | None = None, trust: ssl.SSLContext | None = None) -> None:
        self.url = url.rstrip("/")
        self.tls_urls = tls_urls or {}
        self.trust = trust or ssl.create_default_context()
        self.server: StorefrontHTTPServer | None = None
        self._control = httpx.Client(verify=self.trust, timeout=5, trust_env=False)

    def set_fault(self, job: str, market: str, status: int | None, times: int = -1) -> None:
        rule = {"target": f"{job}/{market}", "status": status, "times": times}
        self._control.post(f"{self.url}/control", json=rule).raise_for_status()


@contextlib.contextmanager
def local_storefront() -> Iterator[Storefront]:
    """Run the plain and the three bad-TLS listeners on ephemeral localhost ports."""
    servers: list[StorefrontHTTPServer] = []
    with TemporaryDirectory() as tmp:
        trust = ssl.create_default_context()
        tls_urls = {}
        try:
            plain = StorefrontHTTPServer(("127.0.0.1", 0))
            servers.append(plain)
            for variant in ("self_signed", "expired", "wrong_host"):
                cert, key = _write_cert(Path(tmp), variant)
                if variant != "self_signed":  # trusted issuer, but otherwise invalid
                    trust.load_verify_locations(cert)
                server_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                server_ctx.load_cert_chain(cert, key)
                srv = StorefrontHTTPServer(("127.0.0.1", 0))
                srv.socket = server_ctx.wrap_socket(srv.socket, server_side=True, do_handshake_on_connect=False)
                servers.append(srv)
                tls_urls[variant] = f"https://127.0.0.1:{srv.server_port}"
            for srv in servers:
                threading.Thread(target=srv.serve_forever, args=(0.05,), daemon=True).start()
            handle = Storefront(f"http://127.0.0.1:{plain.server_port}", tls_urls, trust)
            handle.server = plain
            yield handle
        finally:
            for srv in servers:
                srv.shutdown()
                srv.server_close()


def main() -> None:  # pragma: no cover - container entry point
    StorefrontHTTPServer(("0.0.0.0", 8081)).serve_forever()  # noqa: S104 - container network only


if __name__ == "__main__":  # pragma: no cover
    main()
