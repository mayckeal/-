"""
ws_server.py — WebSocket-сервер (RFC 6455)

Отвечает за:
- Детектирование WS Upgrade-запроса
- Выполнение WebSocket handshake (SHA-1 + base64)
- Чтение / отправку WebSocket-фреймов
- Управление реестром соединений по комнатам (для push-уведомлений)
"""

import hashlib
import base64
import struct
import socket
import threading
import json
from typing import Optional, Dict, Set, Callable


# ─────────────────────────────────────────────────────────────────────────────
# Константы RFC 6455
# ─────────────────────────────────────────────────────────────────────────────

WS_MAGIC   = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

# Опкоды фреймов
OP_CONT    = 0x0
OP_TEXT    = 0x1
OP_BINARY  = 0x2
OP_CLOSE   = 0x8
OP_PING    = 0x9
OP_PONG    = 0xA

RECV_CHUNK = 4096
MAX_MSG    = 1 * 1024 * 1024   # 1 МБ


# ─────────────────────────────────────────────────────────────────────────────
# Реестр соединений (комната → множество соединений)
# ─────────────────────────────────────────────────────────────────────────────

class ConnectionRegistry:
    """
    Хранит активные WS-соединения, сгруппированные по room_code.
    Позволяет серверу разослать обновление всем участникам комнаты.
    """

    def __init__(self):
        self._lock  = threading.RLock()
        # room_code → set of WsConnection
        self._rooms: Dict[str, Set["WsConnection"]] = {}
        # solo: session_id → WsConnection
        self._solo:  Dict[str, "WsConnection"] = {}

    def register_room(self, room_code: str, conn: "WsConnection") -> None:
        with self._lock:
            self._rooms.setdefault(room_code, set()).add(conn)

    def unregister_room(self, room_code: str, conn: "WsConnection") -> None:
        with self._lock:
            s = self._rooms.get(room_code)
            if s:
                s.discard(conn)
                if not s:
                    del self._rooms[room_code]

    def register_solo(self, session_id: str, conn: "WsConnection") -> None:
        with self._lock:
            self._solo[session_id] = conn

    def unregister_solo(self, session_id: str) -> None:
        with self._lock:
            self._solo.pop(session_id, None)

    def broadcast_room(self, room_code: str, message: dict,
                       exclude: Optional["WsConnection"] = None) -> None:
        """Отправляет JSON-сообщение всем игрокам комнаты (можно исключить одного)."""
        with self._lock:
            conns = list(self._rooms.get(room_code, set()))
        text = json.dumps(message, ensure_ascii=False)
        for c in conns:
            if c is not exclude:
                try:
                    c.send_text(text)
                except Exception:
                    pass

    def send_to_room_player(self, room_code: str, player_id: str,
                            message: dict) -> None:
        """Отправляет сообщение конкретному игроку в комнате."""
        with self._lock:
            conns = list(self._rooms.get(room_code, set()))
        text = json.dumps(message, ensure_ascii=False)
        for c in conns:
            if c.player_id == player_id:
                try:
                    c.send_text(text)
                except Exception:
                    pass

    def broadcast_room_all(self, room_code: str, build_fn: Callable[["WsConnection"], dict]) -> None:
        """
        Отправляет каждому игроку комнаты персонализированное сообщение.
        build_fn(conn) → dict — строит сообщение с учётом player_id конкретного соединения.
        """
        with self._lock:
            conns = list(self._rooms.get(room_code, set()))
        for c in conns:
            try:
                msg  = build_fn(c)
                text = json.dumps(msg, ensure_ascii=False)
                c.send_text(text)
            except Exception:
                pass


registry = ConnectionRegistry()


# ─────────────────────────────────────────────────────────────────────────────
# Handshake
# ─────────────────────────────────────────────────────────────────────────────

def is_ws_upgrade(headers: dict) -> bool:
    """Проверяет, является ли HTTP-запрос WebSocket Upgrade-запросом."""
    return (
        headers.get("upgrade", "").lower() == "websocket"
        and "upgrade" in headers.get("connection", "").lower()
        and "sec-websocket-key" in headers
    )


def do_handshake(conn: socket.socket, headers: dict) -> bool:
    """
    Выполняет WebSocket handshake согласно RFC 6455.
    Возвращает True при успехе.
    """
    key = headers.get("sec-websocket-key", "").strip()
    if not key:
        return False

    accept = base64.b64encode(
        hashlib.sha1((key + WS_MAGIC).encode("utf-8")).digest()
    ).decode("utf-8")

    response = (
        "HTTP/1.1 101 Switching Protocols\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Accept: {accept}\r\n"
        "Access-Control-Allow-Origin: *\r\n"
        "\r\n"
    )
    try:
        conn.sendall(response.encode("utf-8"))
        return True
    except OSError:
        return False


# ─────────────────────────────────────────────────────────────────────────────
# Фрейминг RFC 6455
# ─────────────────────────────────────────────────────────────────────────────

def read_frame(conn: socket.socket) -> Optional[tuple]:
    """
    Читает один WebSocket-фрейм из сокета.

    Возвращает (opcode: int, payload: bytes) или None при ошибке/закрытии.

    Структура фрейма (упрощённо):
      Byte 0:  FIN(1) + RSV(3) + opcode(4)
      Byte 1:  MASK(1) + payload_len(7)
      [Extended payload length: 2 или 8 байт]
      [Masking key: 4 байта, если MASK=1]
      [Payload data]
    """
    def recv_exact(n: int) -> Optional[bytes]:
        buf = b""
        while len(buf) < n:
            try:
                chunk = conn.recv(n - len(buf))
            except OSError:
                return None
            if not chunk:
                return None
            buf += chunk
        return buf

    header = recv_exact(2)
    if not header:
        return None

    byte0, byte1 = header
    opcode       = byte0 & 0x0F
    masked       = bool(byte1 & 0x80)
    payload_len  = byte1 & 0x7F

    if payload_len == 126:
        ext = recv_exact(2)
        if not ext:
            return None
        payload_len = struct.unpack("!H", ext)[0]
    elif payload_len == 127:
        ext = recv_exact(8)
        if not ext:
            return None
        payload_len = struct.unpack("!Q", ext)[0]

    if payload_len > MAX_MSG:
        return None

    mask_key = b""
    if masked:
        mask_key = recv_exact(4)
        if not mask_key:
            return None

    payload = recv_exact(payload_len) if payload_len else b""
    if payload is None:
        return None

    if masked:
        payload = bytes(b ^ mask_key[i % 4] for i, b in enumerate(payload))

    return opcode, payload


def build_frame(opcode: int, payload: bytes) -> bytes:
    """
    Строит исходящий WebSocket-фрейм (без маскировки — сервер→клиент).
    """
    length = len(payload)
    header = bytes([0x80 | opcode])   # FIN=1

    if length < 126:
        header += bytes([length])
    elif length < 65536:
        header += bytes([126]) + struct.pack("!H", length)
    else:
        header += bytes([127]) + struct.pack("!Q", length)

    return header + payload


# ─────────────────────────────────────────────────────────────────────────────
# Объект соединения
# ─────────────────────────────────────────────────────────────────────────────

class WsConnection:
    """Представляет одно активное WebSocket-соединение."""

    def __init__(self, conn: socket.socket, addr: tuple):
        self.conn      = conn
        self.addr      = addr
        self.player_id: Optional[str] = None
        self.room_code: Optional[str] = None
        self.session_id: Optional[str] = None
        self._send_lock = threading.Lock()
        self.closed    = False

    def send_text(self, text: str) -> None:
        if self.closed:
            return
        frame = build_frame(OP_TEXT, text.encode("utf-8"))
        with self._send_lock:
            try:
                self.conn.sendall(frame)
            except OSError:
                self.closed = True

    def send_json(self, data: dict) -> None:
        self.send_text(json.dumps(data, ensure_ascii=False))

    def send_close(self) -> None:
        if self.closed:
            return
        frame = build_frame(OP_CLOSE, b"")
        with self._send_lock:
            try:
                self.conn.sendall(frame)
            except OSError:
                pass
        self.closed = True

    def close(self) -> None:
        self.closed = True
        try:
            self.conn.close()
        except OSError:
            pass
