"""Installed-app adapter for its native MCP server (Linux stdio/UDS).

Use only an existing genuine owner registration and an inherited app route.
This private app interface is version-specific; do not discover sockets or
substitute another caller if authorization fails.
"""
from contextlib import suppress
import json
import os
import select
import subprocess
import time
import uuid


class NativeBridgeError(RuntimeError):
    """A bounded diagnostic; never retain raw app errors or response payloads."""
    def __init__(self, kind, *, stage, rpc_code=None, recipient=None):
        super().__init__(kind)
        self.kind = kind
        self.stage = stage
        self.rpc_code = rpc_code if type(rpc_code) is int else None
        self.recipient = recipient

    def diagnostic(self):
        value = {'kind': self.kind, 'stage': self.stage}
        if self.rpc_code is not None:
            value['rpcCode'] = self.rpc_code
        if self.recipient is not None:
            value['recipient'] = self.recipient
        return value


def rpc_failure(error, stage):
    """Classify known failures without persisting potentially private messages."""
    code = error.get('code') if isinstance(error, dict) else None
    message = str(error.get('message', '')) if isinstance(error, dict) else ''
    if 'connect EPERM' in message or 'connect EACCES' in message:
        kind = 'native_socket_access_denied'
    elif 'connect ENOENT' in message or 'connect ECONNREFUSED' in message:
        kind = 'native_socket_unavailable'
    elif code == -32003 and 'permission' in message.lower():
        kind = 'native_authorization_rejected'
    elif 'Codex app tool request failed' in message:
        # The app can hide the actual caller rejection behind this error.
        # Do not claim either authorization failure or route recovery from it.
        kind = 'native_app_request_failed'
    else:
        kind = 'native_rpc_failed'
    return NativeBridgeError(kind, stage=stage, rpc_code=code)


class NativeBridge:
    def __init__(self, config, pipe):
        context = config["nativeContext"]
        self.context = context
        self.seq = 0
        self.buffer = b""
        self.broken = False
        env = dict(os.environ, CODEX_APP_TOOLS_CALLER_HOST_ID=context["host"], CODEX_APP_TOOLS_PIPE_PATH=pipe)
        self.proc = subprocess.Popen([config["nodeBinary"], config["nativeBridgeScript"]], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env)
        try:
            self.rpc("initialize", {"protocolVersion":"2024-11-05", "capabilities":{},
                "clientInfo":{"name":"account-usage-safeguard","version":"1"}})
            self.proc.stdin.write(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
            self.proc.stdin.flush()
        except Exception:
            self.close()
            raise

    @property
    def exited(self):
        """A failed call can show this before the process has been reaped."""
        return self.broken or self.proc.poll() is not None

    def rpc(self, method, params):
        stage = params.get('name', method) if method == 'tools/call' else method
        self.seq += 1
        request = {"jsonrpc":"2.0", "id":self.seq, "method":method, "params":params}
        try:
            self.proc.stdin.write((json.dumps(request)+"\n").encode())
            self.proc.stdin.flush()
        except OSError:
            self.broken = True
            raise
        deadline = time.monotonic()+5
        while time.monotonic() < deadline:
            if b"\n" not in self.buffer:
                if not select.select([self.proc.stdout], [], [], max(0, deadline-time.monotonic()))[0]:
                    break
                chunk = os.read(self.proc.stdout.fileno(), 65536)
                if not chunk:
                    self.broken = True
                    raise NativeBridgeError('native_bridge_exited', stage=stage)
                self.buffer += chunk
            while b"\n" in self.buffer:
                line, self.buffer = self.buffer.split(b"\n", 1)
                try:
                    value = json.loads(line)
                except ValueError:
                    raise NativeBridgeError('native_protocol_error', stage=stage) from None
                if not isinstance(value, dict):
                    raise NativeBridgeError('native_protocol_error', stage=stage)
                if value.get("id") != self.seq:
                    continue
                if "error" in value:
                    raise rpc_failure(value['error'], stage)
                if not isinstance(value.get('result'), dict):
                    raise NativeBridgeError('native_protocol_error', stage=stage)
                return value["result"]
        raise NativeBridgeError('native_rpc_timeout', stage=stage)

    def call(self, tool, arguments):
        result = self.rpc("tools/call", {"name":tool, "arguments":arguments, "_meta":{
            "openai/threadId":self.context["threadId"],
            "openai/turnId":self.context["turnId"],
            "openai/toolCallId":"usage-guard-"+str(uuid.uuid4())}})
        if result.get("isError"):
            # Tool-returned prose can contain private thread/account data.
            raise NativeBridgeError('native_tool_rejected', stage=tool)
        content = result.get('content')
        if not isinstance(content, list):
            raise NativeBridgeError('native_protocol_error', stage=tool)
        texts = [x.get('text') for x in content if isinstance(x, dict) and x.get('type') == 'text']
        if not texts:
            raise NativeBridgeError('native_protocol_error', stage=tool)
        try:
            value = json.loads(texts[0])
        except (ValueError, TypeError):
            raise NativeBridgeError('native_protocol_error', stage=tool) from None
        if not isinstance(value, dict):
            raise NativeBridgeError('native_protocol_error', stage=tool)
        return value

    def send(self, target, prompt):
        reply = self.call("send_message_to_thread", {"threadId":target, "prompt":prompt})
        if reply.get("threadId") != target:
            raise RuntimeError("Native send did not confirm intended target")

    def close(self):
        self.proc.terminate()
        try:
            self.proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        # After a failed send, closing flushes the unsent message into the dead pipe.
        with suppress(OSError):
            self.proc.stdin.close()
        self.proc.stdout.close()


def verify_destination(bridge, thread_id, recipient):
    """Verify one exact configured recipient without coupling its availability."""
    if recipient not in ('foreman', 'parent'):
        raise ValueError('unknown_recipient')
    try:
        value = bridge.call('read_thread', {'threadId': thread_id, 'turnLimit': 1,
                                           'includeOutputs': False, 'maxOutputCharsPerItem': 1})
    except NativeBridgeError as error:
        error.recipient = recipient
        raise
    thread = value.get('thread', {})
    if thread.get('id') != thread_id or (recipient == 'foreman' and thread.get('title') != 'Codex Foreman'):
        raise NativeBridgeError('native_route_identity_mismatch', stage='read_thread', recipient=recipient)
    return True


def verify_bridge(bridge, foreman, parent):
    """Strict read-only preflight still requires both exact destinations."""
    if foreman == parent:
        raise NativeBridgeError('native_route_identity_mismatch', stage='verify_destinations')
    verify_destination(bridge, foreman, 'foreman')
    verify_destination(bridge, parent, 'parent')
    return True
