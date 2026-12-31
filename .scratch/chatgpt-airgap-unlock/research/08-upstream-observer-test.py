#!/usr/bin/env python3
"""Regression tests for header validation and framing checks in 08-upstream-observer.py."""

from __future__ import annotations

import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time


HERE = Path(__file__).resolve().parent
OBSERVER = HERE / "08-upstream-observer.py"
EXPECTED_TOKEN = "expected-upstream-token"
FORBIDDEN_TOKEN = "forbidden-inbound-token"

DEFAULT_OK_RESPONSE = (
    b"HTTP/1.1 200 OK\r\n"
    b"Content-Type: text/plain\r\n"
    b"X-Upstream-Reply: ok\r\n"
    b"Content-Length: 2\r\n"
    b"\r\n"
    b"ok"
)


class FakeUpstream:
    """Raw TCP HTTP responder on 127.0.0.1 that records every raw request."""

    def __init__(self) -> None:
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(16)
        self._sock.settimeout(0.1)
        self.port: int = self._sock.getsockname()[1]
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._next_response: bytes = DEFAULT_OK_RESPONSE
        self.requests: list[tuple[bytes, bytes]] = []
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def reset(self, next_response: bytes = DEFAULT_OK_RESPONSE) -> None:
        with self._lock:
            self.requests.clear()
            self._next_response = next_response

    def snapshot_requests(self) -> list[tuple[bytes, bytes]]:
        with self._lock:
            return list(self.requests)

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                self._handle_client(conn)
            except OSError:
                pass
            finally:
                try:
                    conn.close()
                except OSError:
                    pass

    def _handle_client(self, conn: socket.socket) -> None:
        conn.settimeout(2.0)
        data = bytearray()
        while b"\r\n\r\n" not in data:
            chunk = conn.recv(65536)
            if not chunk:
                break
            data.extend(chunk)
        head, sep, rest = bytes(data).partition(b"\r\n\r\n")
        body = bytearray(rest)
        if sep:
            content_length = 0
            for line in head.split(b"\r\n")[1:]:
                name, colon, value = line.partition(b":")
                if colon and name.strip().lower() == b"content-length":
                    try:
                        content_length = int(value.strip())
                    except ValueError:
                        content_length = 0
                    break
            while len(body) < content_length:
                chunk = conn.recv(65536)
                if not chunk:
                    break
                body.extend(chunk)
        with self._lock:
            self.requests.append((head, bytes(body)))
            response_bytes = self._next_response
        conn.sendall(response_bytes)

    def close(self) -> None:
        self._stop.set()
        try:
            self._sock.close()
        except OSError:
            pass
        self._thread.join(timeout=5)


def reserve_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def wait_for_port(port: int, process: subprocess.Popen[bytes], stderr_path: Path) -> None:
    deadline = time.monotonic() + 5.0
    while True:
        if process.poll() is not None:
            stderr_text = stderr_path.read_text(encoding="utf-8", errors="replace")
            raise RuntimeError(
                f"observer exited early with code {process.returncode}: {stderr_text}"
            )
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return
        except OSError:
            if time.monotonic() >= deadline:
                raise RuntimeError(f"observer did not start listening on 127.0.0.1:{port}")
            time.sleep(0.02)


def send_raw_request(port: int, payload: bytes) -> bytes:
    with socket.create_connection(("127.0.0.1", port), timeout=5.0) as client:
        client.settimeout(5.0)
        client.sendall(payload)
        chunks: list[bytes] = []
        while True:
            chunk = client.recv(65536)
            if not chunk:
                break
            chunks.append(chunk)
        return b"".join(chunks)


def parse_raw_response(raw: bytes) -> tuple[int, bytes, bytes]:
    head, sep, body = raw.partition(b"\r\n\r\n")
    assert sep, f"incomplete HTTP response: {raw!r}"
    status_line = head.split(b"\r\n", 1)[0]
    parts = status_line.split(b" ", 2)
    assert len(parts) >= 2 and parts[0].startswith(b"HTTP/"), (
        f"malformed status line: {status_line!r}"
    )
    return int(parts[1]), head, body


def read_evidence(evidence_path: Path) -> list[dict[str, object]]:
    if not evidence_path.exists():
        return []
    lines = [line for line in evidence_path.read_text(encoding="utf-8").splitlines() if line]
    return [json.loads(line) for line in lines]


def test_folded_request_header(port: int, upstream: FakeUpstream, evidence_path: Path) -> None:
    upstream.reset()
    before = read_evidence(evidence_path)
    raw_req = (
        b"GET /folded-req HTTP/1.1\r\n"
        b"Host: 127.0.0.1\r\n"
        + f"Authorization: Bearer {EXPECTED_TOKEN}\r\n".encode("ascii")
        + b"X-Folded: first\r\n"
        b" second\r\n"
        b"\r\n"
    )
    status, _, _ = parse_raw_response(send_raw_request(port, raw_req))
    assert status == 400, f"expected 400 for folded request header, got {status}"
    assert upstream.snapshot_requests() == [], "folded request reached upstream"
    assert read_evidence(evidence_path) == before, "refused folded request wrote evidence"


def test_folded_response_header(port: int, upstream: FakeUpstream, evidence_path: Path) -> None:
    bad_response = (
        b"HTTP/1.1 200 OK\r\n"
        b"Content-Type: text/plain\r\n"
        b"X-Before-Bad: must-not-relay\r\n"
        b"X-Folded: first\r\n"
        b" second\r\n"
        b"Content-Length: 13\r\n"
        b"\r\n"
        b"upstream-body"
    )
    upstream.reset(bad_response)
    raw_req = (
        b"GET /folded-resp HTTP/1.1\r\n"
        b"Host: 127.0.0.1\r\n"
        + f"Authorization: Bearer {EXPECTED_TOKEN}\r\n".encode("ascii")
        + b"\r\n"
    )
    raw_resp = send_raw_request(port, raw_req)
    status, head, _ = parse_raw_response(raw_resp)
    assert status == 502, f"expected 502 for folded response header, got {status}"
    assert b"X-Folded" not in raw_resp, f"folded header leaked in response: {raw_resp!r}"
    assert b"X-Before-Bad" not in head, f"earlier upstream header leaked before 502: {head!r}"
    assert b"upstream-body" not in raw_resp, f"upstream body leaked on 502: {raw_resp!r}"


def test_transfer_encoding(port: int, upstream: FakeUpstream, evidence_path: Path) -> None:
    cases = [
        (
            b"POST /te-post HTTP/1.1\r\n"
            b"Host: 127.0.0.1\r\n"
            + f"Authorization: Bearer {EXPECTED_TOKEN}\r\n".encode("ascii")
            + b"Transfer-Encoding: chunked\r\n"
            b"\r\n"
            b"0\r\n\r\n"
        ),
        (
            b"GET /te-get HTTP/1.1\r\n"
            b"Host: 127.0.0.1\r\n"
            + f"Authorization: Bearer {EXPECTED_TOKEN}\r\n".encode("ascii")
            + b"transfer-encoding: identity\r\n"
            b"\r\n"
        ),
    ]
    for raw_req in cases:
        upstream.reset()
        before = read_evidence(evidence_path)
        status, _, _ = parse_raw_response(send_raw_request(port, raw_req))
        assert status == 400, f"expected 400 for Transfer-Encoding, got {status}"
        assert upstream.snapshot_requests() == [], "Transfer-Encoding request reached upstream"
        assert read_evidence(evidence_path) == before, "Transfer-Encoding request wrote evidence"


def test_duplicate_content_length(port: int, upstream: FakeUpstream, evidence_path: Path) -> None:
    upstream.reset()
    before = read_evidence(evidence_path)
    raw_req = (
        b"POST /dup-cl HTTP/1.1\r\n"
        b"Host: 127.0.0.1\r\n"
        + f"Authorization: Bearer {EXPECTED_TOKEN}\r\n".encode("ascii")
        + b"Content-Length: 5\r\n"
        b"content-length: 5\r\n"
        b"\r\n"
        b"hello"
    )
    status, _, _ = parse_raw_response(send_raw_request(port, raw_req))
    assert status == 400, f"expected 400 for duplicate Content-Length, got {status}"
    assert upstream.snapshot_requests() == [], "duplicate Content-Length request reached upstream"
    assert read_evidence(evidence_path) == before, "duplicate Content-Length request wrote evidence"


def test_invalid_content_length_values(
    port: int, upstream: FakeUpstream, evidence_path: Path
) -> None:
    for bad_cl in (b"+5", b"-1", b"5, 5", b"abc", b"", b"5 "):
        upstream.reset()
        before = read_evidence(evidence_path)
        raw_req = (
            b"POST /bad-cl HTTP/1.1\r\n"
            b"Host: 127.0.0.1\r\n"
            + f"Authorization: Bearer {EXPECTED_TOKEN}\r\n".encode("ascii")
            + b"Content-Length: "
            + bad_cl
            + b"\r\n\r\n"
            b"hello"
        )
        status, _, _ = parse_raw_response(send_raw_request(port, raw_req))
        assert status == 400, f"expected 400 for Content-Length {bad_cl!r}, got {status}"
        assert upstream.snapshot_requests() == [], (
            f"bad Content-Length {bad_cl!r} reached upstream"
        )
        assert read_evidence(evidence_path) == before, (
            f"bad Content-Length {bad_cl!r} wrote evidence"
        )


def test_duplicate_authorization(port: int, upstream: FakeUpstream, evidence_path: Path) -> None:
    upstream.reset()
    before = read_evidence(evidence_path)
    raw_req = (
        b"GET /dup-auth HTTP/1.1\r\n"
        b"Host: 127.0.0.1\r\n"
        + f"Authorization: Bearer {EXPECTED_TOKEN}\r\n".encode("ascii")
        + f"authorization: Bearer {FORBIDDEN_TOKEN}\r\n".encode("ascii")
        + b"\r\n"
    )
    status, _, _ = parse_raw_response(send_raw_request(port, raw_req))
    assert status == 400, f"expected 400 for duplicate Authorization, got {status}"
    assert upstream.snapshot_requests() == [], "duplicate Authorization request reached upstream"
    assert read_evidence(evidence_path) == before, "duplicate Authorization request wrote evidence"


def test_bad_names_and_control_chars(
    port: int, upstream: FakeUpstream, evidence_path: Path
) -> None:
    bad_requests = [
        b"X-Bad/Name: value\r\n",
        b"X-Space : value\r\n",
        b"X-Null: a\x00b\r\n",
        b"X-Del: a\x7fb\r\n",
    ]
    for bad_header in bad_requests:
        upstream.reset()
        before = read_evidence(evidence_path)
        raw_req = (
            b"GET /bad-req-hdr HTTP/1.1\r\n"
            b"Host: 127.0.0.1\r\n"
            + f"Authorization: Bearer {EXPECTED_TOKEN}\r\n".encode("ascii")
            + bad_header
            + b"\r\n"
        )
        status, _, _ = parse_raw_response(send_raw_request(port, raw_req))
        assert status == 400, f"expected 400 for request header {bad_header!r}, got {status}"
        assert upstream.snapshot_requests() == [], f"bad request {bad_header!r} reached upstream"
        assert read_evidence(evidence_path) == before, f"bad request {bad_header!r} wrote evidence"

    bad_responses = [
        b"X-Bad/Name: value\r\n",
        b"X-Space : value\r\n",
        b"X-Null: a\x00b\r\n",
        b"X-Del: a\x7fb\r\n",
    ]
    for bad_header in bad_responses:
        upstream.reset(
            b"HTTP/1.1 200 OK\r\n"
            b"X-Before: nope\r\n"
            + bad_header
            + b"Content-Length: 2\r\n\r\nok"
        )
        raw_req = (
            b"GET /bad-resp-hdr HTTP/1.1\r\n"
            b"Host: 127.0.0.1\r\n"
            + f"Authorization: Bearer {EXPECTED_TOKEN}\r\n".encode("ascii")
            + b"\r\n"
        )
        raw_resp = send_raw_request(port, raw_req)
        status, head, _ = parse_raw_response(raw_resp)
        assert status == 502, f"expected 502 for response header {bad_header!r}, got {status}"
        assert b"X-Before" not in head, f"earlier header leaked on 502 for {bad_header!r}"


def test_normal_requests_and_sse(port: int, upstream: FakeUpstream, evidence_path: Path) -> None:
    # Normal POST with body and headers
    post_response = (
        b"HTTP/1.1 200 OK\r\n"
        b"Content-Type: application/json\r\n"
        b"X-Upstream-Echo: passed\r\n"
        b"Content-Length: 11\r\n"
        b"\r\n"
        b'{"ok":true}'
    )
    upstream.reset(post_response)
    before = read_evidence(evidence_path)
    req_body = b'{"hello":"world"}'
    raw_post = (
        b"POST /v1/responses HTTP/1.1\r\n"
        b"Host: 127.0.0.1\r\n"
        + f"Authorization: Bearer {EXPECTED_TOKEN}\r\n".encode("ascii")
        + b"Content-Type: application/json\r\n"
        b"X-Custom-Token!#$%&'*+-.^_`|~: hello\tworld\r\n"
        + f"Content-Length: {len(req_body)}\r\n".encode("ascii")
        + b"\r\n"
        + req_body
    )
    status, head, body = parse_raw_response(send_raw_request(port, raw_post))
    assert status == 200, f"expected 200 for normal POST, got {status}"
    assert b"X-Upstream-Echo: passed" in head, f"missing relayed response header: {head!r}"
    assert body == b'{"ok":true}', f"unexpected POST response body: {body!r}"
    forwarded = upstream.snapshot_requests()
    assert len(forwarded) == 1, f"expected 1 forwarded POST, got {len(forwarded)}"
    fwd_head, fwd_body = forwarded[0]
    assert fwd_head.startswith(b"POST /v1/responses HTTP/1.1\r\n"), f"bad fwd head: {fwd_head!r}"
    assert b"X-Custom-Token!#$%&'*+-.^_`|~: hello\tworld" in fwd_head, (
        f"missing forwarded header: {fwd_head!r}"
    )
    assert f"Authorization: Bearer {EXPECTED_TOKEN}".encode("ascii") in fwd_head
    assert fwd_body == req_body, f"forwarded body mismatch: {fwd_body!r}"
    new_evidence = read_evidence(evidence_path)[len(before) :]
    assert new_evidence == [
        {"exact_upstream_token": True, "inbound_token_reused": False}
    ], f"unexpected POST evidence: {new_evidence!r}"

    # Normal GET
    upstream.reset()
    before = read_evidence(evidence_path)
    raw_get = (
        b"GET /v1/models HTTP/1.1\r\n"
        b"Host: 127.0.0.1\r\n"
        + f"Authorization: Bearer {FORBIDDEN_TOKEN}\r\n".encode("ascii")
        + b"X-Trace: req-get\r\n"
        b"\r\n"
    )
    status, head, body = parse_raw_response(send_raw_request(port, raw_get))
    assert status == 200, f"expected 200 for normal GET, got {status}"
    assert b"X-Upstream-Reply: ok" in head
    assert body == b"ok"
    forwarded = upstream.snapshot_requests()
    assert len(forwarded) == 1
    assert forwarded[0][0].startswith(b"GET /v1/models HTTP/1.1\r\n")
    assert b"X-Trace: req-get" in forwarded[0][0]
    new_evidence = read_evidence(evidence_path)[len(before) :]
    assert new_evidence == [
        {"exact_upstream_token": False, "inbound_token_reused": True}
    ], f"unexpected GET evidence: {new_evidence!r}"

    # Normal text/event-stream response
    sse_response = (
        b"HTTP/1.1 200 OK\r\n"
        b"Content-Type: text/event-stream\r\n"
        b"X-Stream-Id: sse-1\r\n"
        b"\r\n"
        b'data: {"type": "response.completed"}\n'
        b"\n"
        b"data: [DONE]\n"
        b"\n"
    )
    upstream.reset(sse_response)
    before = read_evidence(evidence_path)
    raw_sse_req = (
        b"POST /v1/stream HTTP/1.1\r\n"
        b"Host: 127.0.0.1\r\n"
        + f"Authorization: Bearer {EXPECTED_TOKEN}\r\n".encode("ascii")
        + b"Content-Length: 2\r\n"
        b"\r\n"
        b"{}"
    )
    status, head, body = parse_raw_response(send_raw_request(port, raw_sse_req))
    assert status == 200, f"expected 200 for SSE POST, got {status}"
    assert b"X-Stream-Id: sse-1" in head
    assert b'data: {"type": "response.completed"}\n' in body
    assert b"data: [DONE]\n" in body
    new_evidence = read_evidence(evidence_path)[len(before) :]
    assert new_evidence == [
        {"exact_upstream_token": True, "inbound_token_reused": False},
        {"upstream_terminal_completed": True},
    ], f"unexpected SSE evidence: {new_evidence!r}"


def main() -> None:
    tests = [
        test_folded_request_header,
        test_folded_response_header,
        test_transfer_encoding,
        test_duplicate_content_length,
        test_invalid_content_length_values,
        test_duplicate_authorization,
        test_bad_names_and_control_chars,
        test_normal_requests_and_sse,
    ]
    upstream = FakeUpstream()
    try:
        with tempfile.TemporaryDirectory() as tmpdir_str:
            tmpdir = Path(tmpdir_str)
            evidence_path = tmpdir / "evidence.jsonl"
            stderr_path = tmpdir / "observer.stderr"
            observer_port = reserve_loopback_port()
            env = os.environ.copy()
            env["EXPECTED_UPSTREAM_TOKEN"] = EXPECTED_TOKEN
            env["FORBIDDEN_INBOUND_TOKEN"] = FORBIDDEN_TOKEN
            with stderr_path.open("wb") as stderr_file:
                process = subprocess.Popen(
                    [
                        sys.executable,
                        str(OBSERVER),
                        str(observer_port),
                        str(upstream.port),
                        str(evidence_path),
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=stderr_file,
                    env=env,
                )
            try:
                wait_for_port(observer_port, process, stderr_path)
                failures: list[str] = []
                for test_fn in tests:
                    try:
                        test_fn(observer_port, upstream, evidence_path)
                    except AssertionError as exc:
                        failures.append(f"{test_fn.__name__}: {exc}")
                if failures:
                    raise AssertionError("\n".join(failures))
            finally:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
    finally:
        upstream.close()
    print("upstream observer header validation regression passed")


if __name__ == "__main__":
    main()
