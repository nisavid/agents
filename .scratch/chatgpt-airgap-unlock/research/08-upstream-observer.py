#!/usr/bin/env python3
"""THROWAWAY PROTOTYPE ONLY: verify auth replacement while forwarding locally."""

from __future__ import annotations

import email.errors
import email.message
import http.client
import json
import os
import pathlib
import re
import socketserver
import sys
from http.server import BaseHTTPRequestHandler
from typing import Any


LISTEN_PORT = int(sys.argv[1])
TARGET_PORT = int(sys.argv[2])
EVIDENCE_PATH = pathlib.Path(sys.argv[3])
EXPECTED_UPSTREAM_AUTH = f"Bearer {os.environ['EXPECTED_UPSTREAM_TOKEN']}"
FORBIDDEN_INBOUND_AUTH = f"Bearer {os.environ['FORBIDDEN_INBOUND_TOKEN']}"

HEADER_NAME_RE = re.compile(r"[!#$%&'*+\-.^_`|~0-9A-Za-z]+")
HEADER_VALUE_RE = re.compile(r"[\t\x20-\x7e\x80-\xff]*")
CONTENT_LENGTH_RE = re.compile(r"[0-9]+")
MAX_CONTENT_LENGTH = 64 * 1024 * 1024
MAX_CONTENT_LENGTH_DIGITS = 16
HOP_BY_HOP_RESPONSE_HEADERS = frozenset({"connection", "transfer-encoding", "content-length"})
HEADER_PARSE_DEFECTS = (
    email.errors.MissingHeaderBodySeparatorDefect,
    email.errors.FirstHeaderLineIsContinuationDefect,
    email.errors.InvalidHeaderDefect,
    email.errors.MisplacedEnvelopeHeaderDefect,
)


class BareCRHeaderError(Exception):
    """Raised when a raw HTTP header line contains a CR outside its final CRLF."""


def line_has_bare_cr(line: bytes, limit: int | None = None) -> bool:
    if line.endswith(b"\r\n"):
        return b"\r" in line[:-2]
    if limit is not None and limit > 0 and len(line) == limit and not line.endswith(b"\n"):
        return b"\r" in line[:-1]
    return b"\r" in line


class RejectBareCRFile:
    """Wrap a binary stream to reject any bare CR in lines read via readline()."""

    def __init__(self, raw: Any) -> None:
        self._raw = raw

    def readline(self, size: int | None = -1) -> bytes:
        line = self._raw.readline() if size is None else self._raw.readline(size)
        if line_has_bare_cr(line, size):
            raise BareCRHeaderError("bare CR in raw HTTP header line")
        return line

    def __getattr__(self, name: str) -> Any:
        return getattr(self._raw, name)


class StrictHTTPResponse(http.client.HTTPResponse):
    def begin(self) -> None:
        if self.headers is not None or self.fp is None:
            super().begin()
            return
        raw_fp = self.fp
        reader = RejectBareCRFile(raw_fp)
        self.fp = reader
        try:
            super().begin()
        finally:
            if self.fp is reader:
                self.fp = raw_fp


class StrictHTTPConnection(http.client.HTTPConnection):
    response_class = StrictHTTPResponse


def is_valid_header(name: str, value: str) -> bool:
    return (
        HEADER_NAME_RE.fullmatch(name) is not None
        and HEADER_VALUE_RE.fullmatch(value) is not None
    )


def has_header_parse_defect(headers: email.message.Message) -> bool:
    if headers.get_unixfrom() is not None:
        return True
    return any(isinstance(defect, HEADER_PARSE_DEFECTS) for defect in headers.defects)


def append_evidence(record: dict[str, object]) -> None:
    with EVIDENCE_PATH.open("a") as evidence:
        evidence.write(json.dumps(record, sort_keys=True) + "\n")
        evidence.flush()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _send_rejection(self, status: int) -> None:
        if getattr(self, "request_version", "HTTP/0.9") == "HTTP/0.9":
            self.request_version = self.protocol_version
        self.send_response(status)
        self.send_header("Connection", "close")
        self.send_header("Content-Length", "0")
        self.end_headers()
        self.close_connection = True

    def parse_request(self) -> bool:
        if line_has_bare_cr(self.raw_requestline):
            self.command = ""
            self.requestline = ""
            self._send_rejection(400)
            return False
        raw_rfile = self.rfile
        reader = RejectBareCRFile(raw_rfile)
        self.rfile = reader
        try:
            return super().parse_request()
        except BareCRHeaderError:
            self._send_rejection(400)
            return False
        finally:
            if self.rfile is reader:
                self.rfile = raw_rfile

    def _validate_request_headers(self) -> int | None:
        if has_header_parse_defect(self.headers):
            self._send_rejection(400)
            return None
        content_length: int | None = None
        authorization_count = 0
        for name, value in self.headers.items():
            if not is_valid_header(name, value):
                self._send_rejection(400)
                return None
            lower_name = name.lower()
            if lower_name == "transfer-encoding":
                self._send_rejection(400)
                return None
            if lower_name == "content-length":
                if (
                    content_length is not None
                    or len(value) > MAX_CONTENT_LENGTH_DIGITS
                    or CONTENT_LENGTH_RE.fullmatch(value) is None
                ):
                    self._send_rejection(400)
                    return None
                content_length = int(value)
                if content_length > MAX_CONTENT_LENGTH:
                    self._send_rejection(400)
                    return None
            elif lower_name == "authorization":
                authorization_count += 1
                if authorization_count > 1:
                    self._send_rejection(400)
                    return None
        return 0 if content_length is None else content_length

    def do_GET(self) -> None:  # noqa: N802 - stdlib HTTP handler contract
        if self._validate_request_headers() is None:
            return
        self._forward(None)

    def do_POST(self) -> None:  # noqa: N802 - stdlib HTTP handler contract
        length = self._validate_request_headers()
        if length is None:
            return
        self._forward(self.rfile.read(length))

    def _forward(self, body: bytes | None) -> None:
        authorization = self.headers.get("Authorization")
        append_evidence(
            {
                "exact_upstream_token": authorization == EXPECTED_UPSTREAM_AUTH,
                "inbound_token_reused": authorization == FORBIDDEN_INBOUND_AUTH,
            }
        )
        forwarded_headers = {
            name: value
            for name, value in self.headers.items()
            if name.lower() not in {"connection", "host", "content-length"}
        }
        if body is not None:
            forwarded_headers["Content-Length"] = str(len(body))
        connection = StrictHTTPConnection("127.0.0.1", TARGET_PORT, timeout=180)
        try:
            connection.request(self.command, self.path, body=body, headers=forwarded_headers)
            try:
                response = connection.getresponse()
            except BareCRHeaderError:
                self._send_rejection(502)
                return
            if has_header_parse_defect(response.headers):
                self._send_rejection(502)
                return
            relayed_headers: list[tuple[str, str]] = []
            for name, value in response.getheaders():
                if not is_valid_header(name, value):
                    self._send_rejection(502)
                    return
                if name.lower() not in HOP_BY_HOP_RESPONSE_HEADERS:
                    relayed_headers.append((name, value))
            self.send_response(response.status)
            for name, value in relayed_headers:
                # CodeQL recognizes these two .replace calls as the header-injection sanitizer.
                safe_name = name.replace("\r", "").replace("\n", "")
                safe_value = value.replace("\r", "").replace("\n", "")
                self.send_header(safe_name, safe_value)
            self.send_header("Connection", "close")
            self.end_headers()
            if "text/event-stream" in (response.getheader("Content-Type") or "").lower():
                terminal_completed = False
                done_observed = False
                terminal_recorded = False
                try:
                    while True:
                        line = response.readline()
                        if not line:
                            break
                        if line.startswith(b"data:"):
                            payload = line[5:].strip()
                            if payload == b"[DONE]":
                                done_observed = True
                            elif payload:
                                try:
                                    event = json.loads(payload)
                                except (json.JSONDecodeError, UnicodeDecodeError):
                                    pass
                                else:
                                    terminal_completed = terminal_completed or (
                                        isinstance(event, dict)
                                        and event.get("type") == "response.completed"
                                    )
                                    if terminal_completed and not terminal_recorded:
                                        append_evidence(
                                            {
                                                "upstream_terminal_completed": True,
                                            }
                                        )
                                        terminal_recorded = True
                        self.wfile.write(line)
                        self.wfile.flush()
                finally:
                    if not terminal_recorded:
                        append_evidence(
                            {
                                "upstream_done_observed": done_observed,
                                "upstream_terminal_completed": terminal_completed,
                            }
                        )
            else:
                while True:
                    chunk = response.read(65536)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    self.wfile.flush()
        finally:
            connection.close()
            self.close_connection = True

    def log_message(self, _format: str, *_args: object) -> None:
        return


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def main() -> None:
    with Server(("127.0.0.1", LISTEN_PORT), Handler) as server:
        server.serve_forever()


if __name__ == "__main__":
    main()
