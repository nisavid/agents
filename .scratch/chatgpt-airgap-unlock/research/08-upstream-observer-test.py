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
EXPECTED_AUTH_HEADER = f"Authorization: Bearer {EXPECTED_TOKEN}\r\n".encode("ascii")
FORBIDDEN_AUTH_HEADER = f"Authorization: Bearer {FORBIDDEN_TOKEN}\r\n".encode("ascii")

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
        conn.settimeout(5.0)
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


def stop_process(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
            return
        except subprocess.TimeoutExpired:
            process.kill()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass


def is_port_conflict_error(stderr_text: str) -> bool:
    lower = stderr_text.lower()
    return (
        "address already in use" in lower
        or "errno 98" in lower
        or "errno 48" in lower
        or "winerror 10048" in lower
    )


class _PortConflictError(Exception):
    """Raised when another process owns or conflicts with the reserved observer port."""


def wait_for_port(port: int, process: subprocess.Popen[bytes], stderr_path: Path) -> None:
    deadline = time.monotonic() + 20.0
    while True:
        if process.poll() is not None:
            stderr_text = stderr_path.read_text(encoding="utf-8", errors="replace")
            if is_port_conflict_error(stderr_text):
                raise _PortConflictError(
                    f"observer port 127.0.0.1:{port} already in use: {stderr_text}"
                )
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


def start_observer(
    upstream: FakeUpstream,
    evidence_path: Path,
    stderr_path: Path,
    env: dict[str, str],
    *,
    max_attempts: int = 10,
) -> tuple[subprocess.Popen[bytes], int]:
    last_error = "no startup attempts completed"
    for attempt in range(1, max_attempts + 1):
        observer_port = reserve_loopback_port()
        evidence_path.unlink(missing_ok=True)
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
            if process.poll() is not None:
                stderr_text = stderr_path.read_text(encoding="utf-8", errors="replace")
                if is_port_conflict_error(stderr_text):
                    raise _PortConflictError(stderr_text)
                raise RuntimeError(
                    f"observer exited early with code {process.returncode}: {stderr_text}"
                )
            probe_token = f"{os.getpid()}-{attempt}-{time.monotonic_ns()}"
            probe_path = f"/_startup_probe/{probe_token}"
            probe_body = f"probe:{probe_token}".encode("ascii")
            upstream.reset(build_response(body=probe_body))
            probe_harness = Harness(observer_port, upstream, evidence_path, stderr_path)
            try:
                raw_resp = probe_harness.send(build_request(path=probe_path), timeout=5.0)
                status, _, body = parse_raw_response(raw_resp)
            except (OSError, AssertionError, ValueError) as exc:
                raise _PortConflictError(
                    f"startup probe on 127.0.0.1:{observer_port} failed: {exc}"
                ) from exc
            expected_req_line = f"GET {probe_path} HTTP/1.1\r\n".encode("ascii")
            forwarded = upstream.snapshot_requests()
            reached_own_upstream = any(
                head.startswith(expected_req_line) for head, _ in forwarded
            )
            if (
                process.poll() is not None
                or status != 200
                or body != probe_body
                or not reached_own_upstream
                or len(probe_harness.evidence()) != 1
            ):
                raise _PortConflictError(
                    f"startup probe on 127.0.0.1:{observer_port} did not reach this run's upstream"
                )
            upstream.reset()
            evidence_path.unlink(missing_ok=True)
            return process, observer_port
        except _PortConflictError as exc:
            last_error = str(exc)
            stop_process(process)
            upstream.reset()
            evidence_path.unlink(missing_ok=True)
        except BaseException:
            stop_process(process)
            raise
    raise RuntimeError(
        f"failed to start observer on an exclusive port after {max_attempts} attempts: {last_error}"
    )


def parse_raw_response(raw: bytes) -> tuple[int, bytes, bytes]:
    head, sep, body = raw.partition(b"\r\n\r\n")
    assert sep, f"incomplete HTTP response: {raw!r}"
    status_line = head.split(b"\r\n", 1)[0]
    parts = status_line.split(b" ", 2)
    assert len(parts) >= 2 and parts[0].startswith(b"HTTP/"), (
        f"malformed status line: {status_line!r}"
    )
    return int(parts[1]), head, body


def build_request(
    method: str = "GET",
    path: str = "/test",
    headers: bytes = b"",
    body: bytes = b"",
    *,
    auth: bytes = EXPECTED_AUTH_HEADER,
    leading: bytes = b"",
) -> bytes:
    return (
        f"{method} {path} HTTP/1.1\r\n".encode("ascii")
        + leading
        + b"Host: 127.0.0.1\r\n"
        + auth
        + headers
        + b"\r\n"
        + body
    )


def build_response(
    headers: bytes = b"",
    body: bytes = b"upstream-body",
    *,
    include_content_length: bool = True,
) -> bytes:
    cl = f"Content-Length: {len(body)}\r\n".encode("ascii") if include_content_length else b""
    return b"HTTP/1.1 200 OK\r\n" + headers + cl + b"\r\n" + body


class Harness:
    def __init__(
        self,
        port: int,
        upstream: FakeUpstream,
        evidence_path: Path,
        stderr_path: Path,
    ) -> None:
        self.port = port
        self.upstream = upstream
        self.evidence_path = evidence_path
        self.stderr_path = stderr_path

    def send(
        self,
        payload: bytes,
        *,
        shutdown_write: bool = False,
        timeout: float = 5.0,
    ) -> bytes:
        with socket.create_connection(("127.0.0.1", self.port), timeout=timeout) as client:
            client.settimeout(timeout)
            client.sendall(payload)
            if shutdown_write:
                client.shutdown(socket.SHUT_WR)
            chunks: list[bytes] = []
            while True:
                chunk = client.recv(65536)
                if not chunk:
                    break
                chunks.append(chunk)
            return b"".join(chunks)

    def evidence(self) -> list[dict[str, object]]:
        if not self.evidence_path.exists():
            return []
        lines = [
            line for line in self.evidence_path.read_text(encoding="utf-8").splitlines() if line
        ]
        return [json.loads(line) for line in lines]

    def stderr_text(self) -> str:
        if not self.stderr_path.exists():
            return ""
        return self.stderr_path.read_text(encoding="utf-8", errors="replace")

    def reject_request(
        self,
        raw_req: bytes,
        label: str,
        *,
        shutdown_write: bool = False,
    ) -> None:
        self.upstream.reset()
        before = self.evidence()
        status, _, _ = parse_raw_response(
            self.send(raw_req, shutdown_write=shutdown_write)
        )
        assert status == 400, f"expected 400 for {label}, got {status}"
        assert self.upstream.snapshot_requests() == [], f"{label} reached upstream"
        assert self.evidence() == before, f"{label} wrote evidence"

    def reject_response(
        self,
        bad_response: bytes,
        label: str,
        forbidden: tuple[bytes, ...] = (),
        path: str = "/bad-resp",
    ) -> None:
        self.upstream.reset(bad_response)
        raw_resp = self.send(build_request(path=path))
        status, _, _ = parse_raw_response(raw_resp)
        assert status == 502, f"expected 502 for {label}, got {status}"
        assert b"200 OK" not in raw_resp, (
            f"upstream status line leaked on 502 for {label}: {raw_resp!r}"
        )
        for token in forbidden:
            assert token not in raw_resp, f"{token!r} leaked on 502 for {label}: {raw_resp!r}"


def test_folded_headers(h: Harness) -> None:
    h.reject_request(
        build_request(path="/folded-req", headers=b"X-Folded: first\r\n second\r\n"),
        "folded request header",
    )
    h.reject_response(
        build_response(
            b"Content-Type: text/plain\r\n"
            b"X-Before-Bad: must-not-relay\r\n"
            b"X-Folded: first\r\n"
            b" second\r\n"
        ),
        "folded response header",
        forbidden=(b"X-Folded", b"X-Before-Bad", b"upstream-body"),
        path="/folded-resp",
    )


def test_bare_cr_in_request_header(h: Harness) -> None:
    h.reject_request(
        build_request(path="/bare-cr-req", headers=b"X-A: a\rX-B: b\r\n"),
        "bare CR in request header value",
    )


def test_bare_cr_in_response_header(h: Harness) -> None:
    h.reject_response(
        build_response(b"X-Before-Bad: must-not-relay\r\nX-A: a\rX-B: b\r\n"),
        "bare CR in response header value",
        forbidden=(b"X-Before-Bad", b"X-A", b"X-B", b"upstream-body"),
        path="/bare-cr-resp",
    )


def test_cr_cr_lf_hiding_request_header(h: Harness) -> None:
    h.reject_request(
        build_request(
            method="POST",
            path="/cr-hide-te",
            headers=b"X-A: a\r\r\nTransfer-Encoding: chunked\r\n",
            body=b"0\r\n\r\n",
        ),
        "CR-CRLF hiding Transfer-Encoding in request",
    )
    h.reject_request(
        build_request(
            path="/cr-hide-auth",
            headers=b"X-A: a\r\r\n" + FORBIDDEN_AUTH_HEADER + b"X-Null: a\x00b\r\n",
        ),
        "CR-CRLF hiding Authorization/NUL in request",
    )


def test_cr_cr_lf_hiding_response_header(h: Harness) -> None:
    h.reject_response(
        build_response(
            b"X-Before-Bad: must-not-relay\r\n"
            b"X-A: a\r\r\n"
            b"X-Hidden: a\x00b\r\n"
            b"Transfer-Encoding: chunked\r\n"
        ),
        "CR-CRLF hiding later response header",
        forbidden=(b"X-Before-Bad", b"X-A", b"X-Hidden", b"upstream-body"),
        path="/cr-hide-resp",
    )


def test_leading_from_line(h: Harness) -> None:
    from_line = b"From sender@example.com Thu Jan 01 00:00:00 1970\r\n"
    h.reject_request(
        build_request(path="/from-req", leading=from_line),
        "leading From line in request",
    )
    h.reject_response(
        build_response(from_line + b"X-Before-Bad: must-not-relay\r\n"),
        "leading From line in response",
        forbidden=(b"From ", b"X-Before-Bad", b"upstream-body"),
        path="/from-resp",
    )


def test_no_colon_followed_by_transfer_encoding(h: Harness) -> None:
    h.reject_request(
        build_request(
            method="POST",
            path="/no-colon-req",
            headers=b"not-a-header\r\nTransfer-Encoding: chunked\r\n",
            body=b"0\r\n\r\n",
        ),
        "no-colon line followed by Transfer-Encoding in request",
    )
    h.reject_response(
        build_response(
            b"X-Before-Bad: must-not-relay\r\nnot-a-header\r\nTransfer-Encoding: chunked\r\n",
            body=b"0\r\n\r\n",
            include_content_length=False,
        ),
        "no-colon line followed by Transfer-Encoding in response",
        forbidden=(b"X-Before-Bad", b"not-a-header", b"Transfer-Encoding"),
        path="/no-colon-resp",
    )


def test_transfer_encoding(h: Harness) -> None:
    h.reject_request(
        build_request(
            method="POST",
            path="/te-post",
            headers=b"Transfer-Encoding: chunked\r\n",
            body=b"0\r\n\r\n",
        ),
        "POST chunked Transfer-Encoding",
    )
    h.reject_request(
        build_request(path="/te-get", headers=b"transfer-encoding: identity\r\n"),
        "GET identity transfer-encoding",
    )


def test_content_length_checks(h: Harness) -> None:
    h.reject_request(
        build_request(
            method="POST",
            path="/dup-cl",
            headers=b"Content-Length: 5\r\ncontent-length: 5\r\n",
            body=b"hello",
        ),
        "duplicate Content-Length",
    )
    for bad_cl in (b"+5", b"-1", b"5, 5", b"abc", b"", b"5 "):
        h.reject_request(
            build_request(
                method="POST",
                path="/bad-cl",
                headers=b"Content-Length: " + bad_cl + b"\r\n",
                body=b"hello",
            ),
            f"invalid Content-Length {bad_cl!r}",
        )


def test_huge_content_length(h: Harness) -> None:
    for label, method, huge_cl in (
        ("5000-digit Content-Length", "POST", b"9" * 5000),
        ("20-digit Content-Length", "POST", b"9" * 20),
        (
            "just-over-cap Content-Length",
            "POST",
            str(64 * 1024 * 1024 + 1).encode("ascii"),
        ),
        ("over-cap Content-Length", "POST", b"1000000000"),
    ):
        h.reject_request(
            build_request(
                method=method,
                path="/huge-cl",
                headers=b"Content-Length: " + huge_cl + b"\r\n",
            ),
            label,
        )


def test_duplicate_authorization(h: Harness) -> None:
    h.reject_request(
        build_request(
            path="/dup-auth",
            headers=f"authorization: Bearer {FORBIDDEN_TOKEN}\r\n".encode("ascii"),
        ),
        "duplicate Authorization with differing capitalization",
    )


def test_empty_header_name(h: Harness) -> None:
    h.reject_request(
        build_request(path="/empty-name-req", headers=b":v\r\n"),
        "empty header name in request",
    )
    h.reject_response(
        build_response(b"X-Before-Bad: must-not-relay\r\n:v\r\n"),
        "empty header name in response",
        forbidden=(b"X-Before-Bad", b"upstream-body"),
        path="/empty-name-resp",
    )


def test_first_header_line_starts_with_space(h: Harness) -> None:
    h.reject_request(
        build_request(path="/leading-space-req", leading=b" X-Leading-Space: v\r\n"),
        "first header line starting with space in request",
    )
    h.reject_response(
        build_response(b" X-Leading-Space: v\r\nX-Before-Bad: must-not-relay\r\n"),
        "first header line starting with space in response",
        forbidden=(b"X-Leading-Space", b"X-Before-Bad", b"upstream-body"),
        path="/leading-space-resp",
    )


def test_mid_block_from_line(h: Harness) -> None:
    from_line = b"From sender@example.com Thu Jan 01 00:00:00 1970\r\n"
    h.reject_request(
        build_request(path="/mid-from-req", headers=from_line + b"X-After-From: ok\r\n"),
        "mid-block From line in request",
    )
    h.reject_response(
        build_response(
            b"X-Before-Bad: must-not-relay\r\n" + from_line + b"X-After-From: ok\r\n"
        ),
        "mid-block From line in response",
        forbidden=(b"From ", b"X-Before-Bad", b"X-After-From", b"upstream-body"),
        path="/mid-from-resp",
    )


def test_last_from_line(h: Harness) -> None:
    for label_suffix, from_line in (
        ("full mbox", b"From sender@example.com Thu Jan 01 00:00:00 1970\r\n"),
        ("bare From space", b"From \r\n"),
    ):
        h.reject_request(
            build_request(path="/last-from-req", headers=from_line),
            f"last-line From ({label_suffix}) in request",
        )
        h.reject_response(
            build_response(
                b"X-Before-Bad: must-not-relay\r\n"
                b"Content-Length: 13\r\n"
                + from_line,
                include_content_length=False,
            ),
            f"last-line From ({label_suffix}) in response",
            forbidden=(b"From ", b"X-Before-Bad", b"upstream-body"),
            path="/last-from-resp",
        )
    # A legitimate From header (colon immediately after From) remains accepted.
    h.upstream.reset(
        build_response(
            b"Content-Type: text/plain\r\nFrom: upstream@example.com\r\n",
            body=b"ok",
        )
    )
    before = h.evidence()
    status, head, body = parse_raw_response(
        h.send(
            build_request(
                path="/valid-from-header",
                headers=b"From: client@example.com\r\n",
            )
        )
    )
    assert status == 200, f"expected 200 for valid From header, got {status}"
    assert b"From: upstream@example.com" in head
    assert body == b"ok"
    forwarded = h.upstream.snapshot_requests()
    assert len(forwarded) == 1
    assert b"From: client@example.com" in forwarded[0][0]
    assert h.evidence()[len(before) :] == [
        {"exact_upstream_token": True, "inbound_token_reused": False}
    ]


def test_empty_first_line_folded_headers(h: Harness) -> None:
    for label_suffix, raw_header in (
        ("space continuation", b"X-A:\r\n value\r\n"),
        ("tab continuation", b"X-A:\r\n\tvalue\r\n"),
        ("non-empty tab continuation", b"X-Folded: first\r\n\tsecond\r\n"),
    ):
        h.reject_request(
            build_request(path="/folded-empty-req", headers=raw_header),
            f"folded request header ({label_suffix})",
        )
        h.reject_response(
            build_response(
                b"Content-Type: text/plain\r\n"
                b"X-Before-Bad: must-not-relay\r\n"
                + raw_header
            ),
            f"folded response header ({label_suffix})",
            forbidden=(b"X-A", b"X-Folded", b"X-Before-Bad", b"upstream-body"),
            path="/folded-empty-resp",
        )
    h.reject_request(
        build_request(path="/leading-tab-req", leading=b"\tX-Leading-Tab: v\r\n"),
        "first header line starting with tab in request",
    )
    h.reject_response(
        build_response(b"\tX-Leading-Tab: v\r\nX-Before-Bad: must-not-relay\r\n"),
        "first header line starting with tab in response",
        forbidden=(b"X-Leading-Tab", b"X-Before-Bad", b"upstream-body"),
        path="/leading-tab-resp",
    )


def test_leading_whitespace_start_lines_allowed(h: Harness) -> None:
    for label, prefix in (("space", b" "), ("tab", b"\t")):
        # Request line starting with space or tab must not be refused as a continuation line.
        h.upstream.reset()
        before = h.evidence()
        raw_req = (
            prefix
            + b"GET /leading-ws-req HTTP/1.1\r\n"
            + b"Host: 127.0.0.1\r\n"
            + EXPECTED_AUTH_HEADER
            + b"\r\n"
        )
        status, _, body = parse_raw_response(h.send(raw_req))
        assert status == 200, (
            f"expected 200 for request line starting with {label}, got {status}"
        )
        assert body == b"ok"
        assert len(h.upstream.snapshot_requests()) == 1
        assert h.evidence()[len(before) :] == [
            {"exact_upstream_token": True, "inbound_token_reused": False}
        ]

        # Response status line starting with space or tab must not be refused.
        h.upstream.reset(
            prefix + b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok"
        )
        before = h.evidence()
        status, _, body = parse_raw_response(
            h.send(build_request(path="/leading-ws-resp"))
        )
        assert status == 200, (
            f"expected 200 for status line starting with {label}, got {status}"
        )
        assert body == b"ok"
        assert h.evidence()[len(before) :] == [
            {"exact_upstream_token": True, "inbound_token_reused": False}
        ]

    # 100 Continue followed by a leading-space final status line must succeed.
    h.upstream.reset(
        b"HTTP/1.1 100 Continue\r\n"
        b"X-Interim: ok\r\n"
        b"\r\n"
        b" HTTP/1.1 200 OK\r\n"
        b"Content-Length: 2\r\n"
        b"\r\n"
        b"ok"
    )
    status, _, body = parse_raw_response(
        h.send(build_request(path="/continue-leading-space"))
    )
    assert status == 200, f"expected 200 after 100 Continue, got {status}"
    assert body == b"ok"

    # Bad headers after 100 Continue must still be rejected with 502.
    h.reject_response(
        b"HTTP/1.1 100 Continue\r\n"
        b"\r\n"
        b"HTTP/1.1 200 OK\r\n"
        b"X-Before-Bad: must-not-relay\r\n"
        b"X-A:\r\n"
        b" value\r\n"
        b"Content-Length: 2\r\n"
        b"\r\n"
        b"ok",
        "empty-first-line folded header after 100 Continue",
        forbidden=(b"X-Before-Bad", b"X-A"),
        path="/continue-bad-fold",
    )


def test_get_with_nonzero_content_length(h: Harness) -> None:
    h.reject_request(
        build_request(
            method="GET",
            path="/get-nonzero-cl",
            headers=b"Content-Length: 5\r\n",
            body=b"hello",
        ),
        "GET with non-zero Content-Length and body",
    )
    h.reject_request(
        build_request(
            method="GET",
            path="/get-nonzero-cl-no-body",
            headers=b"Content-Length: 1\r\n",
        ),
        "GET with non-zero Content-Length without body",
        shutdown_write=True,
    )
    # GET with Content-Length: 0 remains accepted.
    h.upstream.reset()
    before = h.evidence()
    status, _, body = parse_raw_response(
        h.send(build_request(method="GET", path="/get-zero-cl", headers=b"Content-Length: 0\r\n"))
    )
    assert status == 200, f"expected 200 for GET with Content-Length: 0, got {status}"
    assert body == b"ok"
    assert len(h.upstream.snapshot_requests()) == 1
    assert h.evidence()[len(before) :] == [
        {"exact_upstream_token": True, "inbound_token_reused": False}
    ]


def test_truncated_post_body(h: Harness) -> None:
    h.reject_request(
        build_request(
            method="POST",
            path="/truncated-post-partial",
            headers=b"Content-Length: 5\r\n",
            body=b"hel",
        ),
        "POST truncated mid-body",
        shutdown_write=True,
    )
    h.reject_request(
        build_request(
            method="POST",
            path="/truncated-post-empty",
            headers=b"Content-Length: 5\r\n",
            body=b"",
        ),
        "POST truncated immediately after blank line",
        shutdown_write=True,
    )
    h.reject_request(
        b"POST /truncated-before-blank HTTP/1.1\r\n"
        b"Host: 127.0.0.1\r\n"
        + EXPECTED_AUTH_HEADER
        + b"Content-Length: 5\r\n",
        "POST closed before header-terminating blank line",
        shutdown_write=True,
    )
    h.reject_request(
        b"POST /truncated-before-blank-zero HTTP/1.1\r\n"
        b"Host: 127.0.0.1\r\n"
        + EXPECTED_AUTH_HEADER
        + b"Content-Length: 0\r\n",
        "POST with Content-Length: 0 closed before blank line",
        shutdown_write=True,
    )
    h.reject_request(
        b"POST /truncated-mid-header HTTP/1.1\r\n"
        b"Host: 127.0.0.1\r\n"
        + EXPECTED_AUTH_HEADER
        + b"Content-Length: 5",
        "POST closed mid-header before blank line",
        shutdown_write=True,
    )


def test_authorization_trailing_ows_stripped(h: Harness) -> None:
    cases = (
        (
            "expected token with trailing space",
            f"Authorization: Bearer {EXPECTED_TOKEN} \r\n".encode("ascii"),
            f"Authorization: Bearer {EXPECTED_TOKEN}".encode("ascii"),
            {"exact_upstream_token": True, "inbound_token_reused": False},
        ),
        (
            "expected token with trailing tab",
            f"Authorization: Bearer {EXPECTED_TOKEN}\t\r\n".encode("ascii"),
            f"Authorization: Bearer {EXPECTED_TOKEN}".encode("ascii"),
            {"exact_upstream_token": True, "inbound_token_reused": False},
        ),
        (
            "forbidden token with lowercase name and trailing space/tab",
            f"authorization: Bearer {FORBIDDEN_TOKEN} \t \r\n".encode("ascii"),
            f"authorization: Bearer {FORBIDDEN_TOKEN}".encode("ascii"),
            {"exact_upstream_token": False, "inbound_token_reused": True},
        ),
    )
    for label, raw_auth, expected_fwd_line, expected_evidence in cases:
        h.upstream.reset()
        before = h.evidence()
        status, _, body = parse_raw_response(
            h.send(build_request(path="/auth-ows", auth=raw_auth))
        )
        assert status == 200, f"expected 200 for {label}, got {status}"
        assert body == b"ok"
        assert h.evidence()[len(before) :] == [expected_evidence], (
            f"evidence mismatch for {label}: {h.evidence()[len(before):]!r}"
        )
        forwarded = h.upstream.snapshot_requests()
        assert len(forwarded) == 1, f"expected 1 forwarded request for {label}"
        auth_lines = [
            line
            for line in forwarded[0][0].split(b"\r\n")[1:]
            if line.lower().startswith(b"authorization:")
        ]
        assert auth_lines == [expected_fwd_line], (
            f"forwarded Authorization mismatch for {label}: {auth_lines!r}"
        )


def test_http09_rejected(h: Harness) -> None:
    stderr_before = h.stderr_text()
    h.reject_request(b"GET /http09\r\n", "HTTP/0.9 simple GET")
    h.reject_request(b"POST /http09\r\n", "HTTP/0.9 simple POST")
    h.reject_request(b"GET /http09-explicit HTTP/0.9\r\n\r\n", "explicit HTTP/0.9 GET")
    stderr_after = h.stderr_text()
    assert stderr_after == stderr_before, (
        f"observer wrote stderr on HTTP/0.9 requests: {stderr_after!r}"
    )
    assert "Traceback" not in stderr_after and "AttributeError" not in stderr_after, (
        f"observer logged traceback on HTTP/0.9 requests: {stderr_after!r}"
    )


def test_bad_names_and_control_chars(h: Harness) -> None:
    for bad_header in (
        b"X-Bad/Name: value\r\n",
        b"X-Space : value\r\n",
        b"X-Null: a\x00b\r\n",
        b"X-Del: a\x7fb\r\n",
    ):
        h.reject_request(
            build_request(path="/bad-req-hdr", headers=bad_header),
            f"request header {bad_header!r}",
        )
        h.reject_response(
            build_response(b"X-Before: nope\r\n" + bad_header, body=b"ok"),
            f"response header {bad_header!r}",
            forbidden=(b"X-Before",),
            path="/bad-resp-hdr",
        )


def test_obs_text_header_relayed(h: Harness) -> None:
    h.upstream.reset(
        build_response(
            b"Content-Type: text/plain\r\nX-Obs-Resp: \x80\x85caf\xe9\xff\r\n",
            body=b"ok",
        )
    )
    before = h.evidence()
    raw_req = build_request(path="/obs-text", headers=b"X-Obs-Req: caf\xe9\x80\x85\xff\r\n")
    status, head, body = parse_raw_response(h.send(raw_req))
    assert status == 200, f"expected 200 for obs-text headers, got {status}"
    assert b"X-Obs-Resp: \x80\x85caf\xe9\xff" in head, f"missing obs-text response header: {head!r}"
    assert body == b"ok", f"unexpected obs-text body: {body!r}"
    forwarded = h.upstream.snapshot_requests()
    assert len(forwarded) == 1, f"expected 1 forwarded obs-text request, got {len(forwarded)}"
    assert b"X-Obs-Req: caf\xe9\x80\x85\xff" in forwarded[0][0], (
        f"missing obs-text forwarded header: {forwarded[0][0]!r}"
    )
    assert h.evidence()[len(before) :] == [
        {"exact_upstream_token": True, "inbound_token_reused": False}
    ]


def test_normal_requests_and_sse(h: Harness) -> None:
    # Normal POST with body and headers
    h.upstream.reset(
        build_response(
            b"Content-Type: application/json\r\nX-Upstream-Echo: passed\r\n",
            body=b'{"ok":true}',
        )
    )
    before = h.evidence()
    req_body = b'{"hello":"world"}'
    raw_post = build_request(
        method="POST",
        path="/v1/responses",
        headers=(
            b"Content-Type: application/json\r\n"
            b"X-Custom-Token!#$%&'*+-.^_`|~: hello\tworld\r\n"
            + f"Content-Length: {len(req_body)}\r\n".encode("ascii")
        ),
        body=req_body,
    )
    status, head, body = parse_raw_response(h.send(raw_post))
    assert status == 200, f"expected 200 for normal POST, got {status}"
    assert b"X-Upstream-Echo: passed" in head, f"missing relayed response header: {head!r}"
    assert body == b'{"ok":true}', f"unexpected POST response body: {body!r}"
    forwarded = h.upstream.snapshot_requests()
    assert len(forwarded) == 1, f"expected 1 forwarded POST, got {len(forwarded)}"
    fwd_head, fwd_body = forwarded[0]
    assert fwd_head.startswith(b"POST /v1/responses HTTP/1.1\r\n"), f"bad fwd head: {fwd_head!r}"
    assert b"X-Custom-Token!#$%&'*+-.^_`|~: hello\tworld" in fwd_head, (
        f"missing forwarded header: {fwd_head!r}"
    )
    assert f"Authorization: Bearer {EXPECTED_TOKEN}".encode("ascii") in fwd_head
    assert fwd_body == req_body, f"forwarded body mismatch: {fwd_body!r}"
    assert h.evidence()[len(before) :] == [
        {"exact_upstream_token": True, "inbound_token_reused": False}
    ]

    # Normal GET
    h.upstream.reset()
    before = h.evidence()
    raw_get = build_request(
        path="/v1/models",
        headers=b"X-Trace: req-get\r\n",
        auth=FORBIDDEN_AUTH_HEADER,
    )
    status, head, body = parse_raw_response(h.send(raw_get))
    assert status == 200, f"expected 200 for normal GET, got {status}"
    assert b"X-Upstream-Reply: ok" in head
    assert body == b"ok"
    forwarded = h.upstream.snapshot_requests()
    assert len(forwarded) == 1
    assert forwarded[0][0].startswith(b"GET /v1/models HTTP/1.1\r\n")
    assert b"X-Trace: req-get" in forwarded[0][0]
    assert h.evidence()[len(before) :] == [
        {"exact_upstream_token": False, "inbound_token_reused": True}
    ]

    # Normal text/event-stream response
    h.upstream.reset(
        build_response(
            b"Content-Type: text/event-stream\r\nX-Stream-Id: sse-1\r\n",
            body=b'data: {"type": "response.completed"}\n\ndata: [DONE]\n\n',
            include_content_length=False,
        )
    )
    before = h.evidence()
    raw_sse_req = build_request(
        method="POST",
        path="/v1/stream",
        headers=b"Content-Length: 2\r\n",
        body=b"{}",
    )
    status, head, body = parse_raw_response(h.send(raw_sse_req))
    assert status == 200, f"expected 200 for SSE POST, got {status}"
    assert b"X-Stream-Id: sse-1" in head
    assert b'data: {"type": "response.completed"}\n' in body
    assert b"data: [DONE]\n" in body
    assert h.evidence()[len(before) :] == [
        {"exact_upstream_token": True, "inbound_token_reused": False},
        {"upstream_terminal_completed": True},
    ]


def main() -> None:
    tests = [
        test_folded_headers,
        test_bare_cr_in_request_header,
        test_bare_cr_in_response_header,
        test_cr_cr_lf_hiding_request_header,
        test_cr_cr_lf_hiding_response_header,
        test_leading_from_line,
        test_no_colon_followed_by_transfer_encoding,
        test_transfer_encoding,
        test_content_length_checks,
        test_huge_content_length,
        test_duplicate_authorization,
        test_empty_header_name,
        test_first_header_line_starts_with_space,
        test_mid_block_from_line,
        test_last_from_line,
        test_empty_first_line_folded_headers,
        test_leading_whitespace_start_lines_allowed,
        test_get_with_nonzero_content_length,
        test_truncated_post_body,
        test_authorization_trailing_ows_stripped,
        test_http09_rejected,
        test_bad_names_and_control_chars,
        test_obs_text_header_relayed,
        test_normal_requests_and_sse,
    ]
    upstream = FakeUpstream()
    try:
        with tempfile.TemporaryDirectory() as tmpdir_str:
            tmpdir = Path(tmpdir_str)
            evidence_path = tmpdir / "evidence.jsonl"
            stderr_path = tmpdir / "observer.stderr"
            env = os.environ.copy()
            env["EXPECTED_UPSTREAM_TOKEN"] = EXPECTED_TOKEN
            env["FORBIDDEN_INBOUND_TOKEN"] = FORBIDDEN_TOKEN
            process, observer_port = start_observer(
                upstream, evidence_path, stderr_path, env
            )
            try:
                harness = Harness(observer_port, upstream, evidence_path, stderr_path)
                failures: list[str] = []
                for test_fn in tests:
                    try:
                        test_fn(harness)
                    except AssertionError as exc:
                        failures.append(f"{test_fn.__name__}: {exc}")
                stderr_text = harness.stderr_text()
                if "Traceback" in stderr_text:
                    failures.append(f"observer stderr contained traceback: {stderr_text}")
                if failures:
                    raise AssertionError("\n".join(failures))
            finally:
                stop_process(process)
    finally:
        upstream.close()
    print("upstream observer header validation regression passed")


if __name__ == "__main__":
    main()
