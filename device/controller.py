#!/usr/bin/env python3
"""Physical Grok Bot — virtual desk-device controller.

Serves the circular face UI and drives the tap → listen → think → speak
state machine over WebSocket. Cloud voice is mocked for now; swap in a
real Grok realtime voice client via CloudVoiceClient later.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import mimetypes
import os
import random
import socket
import struct
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional
from urllib.parse import unquote, urlparse

ROOT = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(ROOT)
FACE_DIR = os.path.join(REPO, "face")

HOST_DEFAULT = "0.0.0.0"
PORT_DEFAULT = 8765

# UX timings (seconds)
LISTEN_CAPTURE_S = 1.6          # mock VAD / utterance length
THINK_S = 1.4
SPEAK_S = 2.2
LISTENING_IDLE_TIMEOUT_S = 20.0  # silence in LISTENING → IDLE
ERROR_HOLD_S = 2.5
MULTITURN_GAP_S = 0.9            # brief beat between speak → next listen

STATES = ("IDLE", "LISTENING", "THINKING", "SPEAKING", "ERROR")

# Short warm mock replies — no em dashes.
MOCK_REPLIES = [
    "Hey. I'm here. What's on your mind?",
    "Got it. Tell me more.",
    "Interesting. Want me to dig into that?",
    "Sure thing. I'm listening.",
    "Okay. Let's figure this out together.",
    "Nice. What should we do next?",
]


# ---------------------------------------------------------------------------
# Cloud voice hook (mock now, real Grok API later)
# ---------------------------------------------------------------------------


class CloudVoiceClient:
    """Interface for Grok realtime voice.

    Replace `transcribe_and_reply` with a real streaming API later. The
    controller only needs a short text reply (and eventually audio) back.
    """

    def __init__(self, replies: Optional[list[str]] = None) -> None:
        self._replies = list(replies or MOCK_REPLIES)

    def transcribe_and_reply(self, _audio_pcm: Optional[bytes] = None) -> str:
        """Mock: ignore mic audio and return a warm canned reply."""
        time.sleep(0.05)  # stand-in for a network hop
        return random.choice(self._replies)

    # Future hooks:
    # def connect(self, api_key: str) -> None: ...
    # def stream_user_audio(self, chunk: bytes) -> None: ...
    # def on_assistant_audio(self, callback) -> None: ...


# ---------------------------------------------------------------------------
# Minimal WebSocket (RFC 6455) — stdlib only
# ---------------------------------------------------------------------------


def _ws_accept_key(client_key: str) -> str:
    guid = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
    digest = hashlib.sha1((client_key + guid).encode("utf-8")).digest()
    return base64.b64encode(digest).decode("ascii")


def _recvexact(conn: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = conn.recv(n - len(buf))
        if not chunk:
            return bytes(buf)
        buf.extend(chunk)
    return bytes(buf)


def _ws_recv_frame(conn: socket.socket) -> tuple[int, bytes]:
    header = _recvexact(conn, 2)
    if len(header) < 2:
        return -1, b""
    b1, b2 = header[0], header[1]
    opcode = b1 & 0x0F
    masked = (b2 & 0x80) != 0
    length = b2 & 0x7F
    if length == 126:
        length = struct.unpack("!H", _recvexact(conn, 2))[0]
    elif length == 127:
        length = struct.unpack("!Q", _recvexact(conn, 8))[0]
    mask = _recvexact(conn, 4) if masked else b""
    payload = _recvexact(conn, length) if length else b""
    if masked and payload:
        payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
    return opcode, payload


def _ws_send_frame(conn: socket.socket, opcode: int, payload: bytes) -> None:
    header = bytearray()
    header.append(0x80 | (opcode & 0x0F))
    n = len(payload)
    if n < 126:
        header.append(n)
    elif n < (1 << 16):
        header.append(126)
        header.extend(struct.pack("!H", n))
    else:
        header.append(127)
        header.extend(struct.pack("!Q", n))
    conn.sendall(bytes(header) + payload)


# ---------------------------------------------------------------------------
# State machine
# ---------------------------------------------------------------------------


class BotController:
    def __init__(self, voice: Optional[CloudVoiceClient] = None) -> None:
        self.voice = voice or CloudVoiceClient()
        self.state = "IDLE"
        self.last_reply = ""
        self._lock = threading.RLock()
        self._clients: set[socket.socket] = set()
        self._clients_lock = threading.Lock()
        self._gen = 0  # bumped to cancel in-flight turn threads
        self._idle_deadline: Optional[float] = None
        threading.Thread(target=self._watch_idle, daemon=True).start()

    # -- WebSocket fan-out --------------------------------------------------

    def add_client(self, conn: socket.socket) -> None:
        with self._clients_lock:
            self._clients.add(conn)
        self._send(conn, {"type": "state", "state": self.state})

    def remove_client(self, conn: socket.socket) -> None:
        with self._clients_lock:
            self._clients.discard(conn)

    def broadcast(self, msg: dict) -> None:
        data = json.dumps(msg).encode("utf-8")
        dead: list[socket.socket] = []
        with self._clients_lock:
            clients = list(self._clients)
        for c in clients:
            try:
                _ws_send_frame(c, 0x1, data)
            except OSError:
                dead.append(c)
        for c in dead:
            self.remove_client(c)

    def _send(self, conn: socket.socket, msg: dict) -> None:
        try:
            _ws_send_frame(conn, 0x1, json.dumps(msg).encode("utf-8"))
        except OSError:
            self.remove_client(conn)

    # -- state --------------------------------------------------------------

    def set_state(self, state: str) -> None:
        state = state.upper()
        if state not in STATES:
            return
        with self._lock:
            self.state = state
            if state == "LISTENING":
                self._idle_deadline = time.monotonic() + LISTENING_IDLE_TIMEOUT_S
            else:
                self._idle_deadline = None
        extra = f"  ·  {self.last_reply}" if state == "SPEAKING" and self.last_reply else ""
        print(f"[state] {state}{extra}")
        self.broadcast({"type": "state", "state": state})

    def handle_event(self, event: dict) -> None:
        etype = str(event.get("type", "")).lower()
        if etype in ("hello", "ping"):
            self.broadcast({"type": "state", "state": self.state})
        elif etype == "tap":
            self.on_tap()
        elif etype == "longpress":
            self.on_longpress()
        elif etype == "error":
            self.force_error()
        elif etype == "reset":
            self.reset()
        elif etype == "force_state":
            self.force_state(str(event.get("state", "")).upper())

    def on_tap(self) -> None:
        with self._lock:
            state = self.state
        if state == "LISTENING":
            # Tap again cancels the open turn.
            print("[input] tap → cancel")
            self._cancel_to_idle()
        elif state in ("IDLE", "ERROR"):
            print("[input] tap → listen")
            self._begin_session()
        elif state in ("THINKING", "SPEAKING"):
            # Interrupt and reopen listening.
            print("[input] tap → interrupt → listen")
            self._begin_session()

    def on_longpress(self) -> None:
        print("[input] long-press → idle")
        self._cancel_to_idle()

    def force_state(self, state: str) -> None:
        state = state.upper()
        if state not in STATES:
            return
        with self._lock:
            self._gen += 1
        if state == "SPEAKING":
            self.last_reply = random.choice(MOCK_REPLIES)
        self.set_state(state)
        if state == "SPEAKING":
            gen = self._snapshot_gen()
            threading.Thread(target=self._hold_then, args=(gen, SPEAK_S, "LISTENING"), daemon=True).start()
        elif state == "ERROR":
            gen = self._snapshot_gen()
            threading.Thread(target=self._hold_then, args=(gen, ERROR_HOLD_S, "IDLE"), daemon=True).start()

    def force_error(self) -> None:
        self.force_state("ERROR")

    def reset(self) -> None:
        print("[input] reset")
        self._cancel_to_idle()

    # -- session / turn pipeline --------------------------------------------

    def _snapshot_gen(self) -> int:
        with self._lock:
            return self._gen

    def _alive(self, gen: int) -> bool:
        with self._lock:
            return self._gen == gen

    def _begin_session(self) -> None:
        with self._lock:
            self._gen += 1
            gen = self._gen
        self.last_reply = ""
        self.set_state("LISTENING")
        threading.Thread(target=self._session_loop, args=(gen,), daemon=True).start()

    def _cancel_to_idle(self) -> None:
        with self._lock:
            self._gen += 1
        self.last_reply = ""
        self.set_state("IDLE")

    def _session_loop(self, gen: int) -> None:
        """Mock multi-turn: listen → think → speak → listen … until cancel/idle."""
        first = True
        while self._alive(gen):
            if not first:
                time.sleep(MULTITURN_GAP_S)
                if not self._alive(gen):
                    return
                self.set_state("LISTENING")
            first = False

            # Mock mic open / VAD endpoint.
            time.sleep(LISTEN_CAPTURE_S)
            if not self._alive(gen):
                return

            self.set_state("THINKING")
            reply = self.voice.transcribe_and_reply(None)
            # Keep THINKING visible even if the mock round-trip is instant.
            time.sleep(max(0.0, THINK_S - 0.05))
            if not self._alive(gen):
                return

            self.last_reply = reply
            self.set_state("SPEAKING")
            # Future: play reply audio on the speaker here.
            time.sleep(SPEAK_S)
            if not self._alive(gen):
                return
            # Loop → LISTENING (multi-turn stays open).

    def _hold_then(self, gen: int, delay: float, next_state: str) -> None:
        time.sleep(delay)
        if not self._alive(gen):
            return
        self.set_state(next_state)

    def _watch_idle(self) -> None:
        while True:
            time.sleep(0.25)
            with self._lock:
                deadline = self._idle_deadline
                state = self.state
            if state == "LISTENING" and deadline is not None and time.monotonic() >= deadline:
                print("[idle] listening silence timeout → IDLE")
                self._cancel_to_idle()


# ---------------------------------------------------------------------------
# HTTP + WebSocket server
# ---------------------------------------------------------------------------


class FaceHandler(BaseHTTPRequestHandler):
    controller: BotController
    face_dir: str = FACE_DIR
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args) -> None:
        print(f"[http] {self.address_string()} {fmt % args}")

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path == "/ws":
            self._upgrade_websocket()
            return
        if parsed.path in ("/api/state", "/state"):
            body = json.dumps({"state": self.controller.state}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self._serve_static(parsed.path)

    def _serve_static(self, path: str) -> None:
        if path in ("", "/"):
            path = "/index.html"
        rel = unquote(path.lstrip("/"))
        if ".." in rel.split(os.sep) or ".." in rel.split("/"):
            self.send_error(400, "Bad path")
            return
        full = os.path.normpath(os.path.join(self.face_dir, rel))
        face_root = os.path.normpath(self.face_dir)
        if full != face_root and not full.startswith(face_root + os.sep):
            self.send_error(403, "Forbidden")
            return
        if not os.path.isfile(full):
            self.send_error(404, "Not found")
            return
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        with open(full, "rb") as f:
            data = f.read()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    def _upgrade_websocket(self) -> None:
        key = self.headers.get("Sec-WebSocket-Key")
        if not key:
            self.send_error(400, "Missing Sec-WebSocket-Key")
            return
        accept = _ws_accept_key(key)
        self.send_response(101, "Switching Protocols")
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", accept)
        self.end_headers()
        try:
            self.wfile.flush()
        except OSError:
            return

        conn = self.connection
        self.close_connection = True
        self.controller.add_client(conn)
        try:
            while True:
                opcode, payload = _ws_recv_frame(conn)
                if opcode in (-1, 0x8):
                    break
                if opcode == 0x9:
                    _ws_send_frame(conn, 0xA, payload)
                    continue
                if opcode == 0xA:
                    continue
                if opcode != 0x1:
                    continue
                try:
                    event = json.loads(payload.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError):
                    continue
                if isinstance(event, dict):
                    self.controller.handle_event(event)
        except OSError:
            pass
        finally:
            self.controller.remove_client(conn)
            try:
                conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                conn.close()
            except OSError:
                pass

    def finish(self) -> None:
        if self.path.startswith("/ws"):
            return
        try:
            super().finish()
        except OSError:
            pass


def main() -> None:
    parser = argparse.ArgumentParser(description="Physical Grok Bot desk-device controller")
    parser.add_argument("--host", default=HOST_DEFAULT)
    parser.add_argument("--port", type=int, default=PORT_DEFAULT)
    args = parser.parse_args()

    if not os.path.isdir(FACE_DIR):
        raise SystemExit(f"Face directory missing: {FACE_DIR}")

    controller = BotController(CloudVoiceClient())
    handler = type(
        "BoundFaceHandler",
        (FaceHandler,),
        {"controller": controller, "face_dir": FACE_DIR},
    )
    server = ThreadingHTTPServer((args.host, args.port), handler)

    print("=" * 56)
    print("  Physical Grok Bot  ·  virtual desk device")
    print("=" * 56)
    print(f"  Face UI   http://127.0.0.1:{args.port}/")
    print(f"  WebSocket ws://127.0.0.1:{args.port}/ws")
    print()
    print("  Tap the face (or press Space) to talk.")
    print("  Long-press (~700ms) or press I to idle.")
    print("  Keys: 1–5 force states · E error · R reset")
    print("=" * 56)

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[shutdown]")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
