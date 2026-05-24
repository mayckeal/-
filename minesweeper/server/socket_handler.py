"""
socket_handler.py — Обработка TCP-соединений

Теперь поддерживает два режима:
  1. WebSocket: если запрос содержит Upgrade: websocket — выполняем handshake
     и передаём соединение в ws_handler.run_ws_connection()
  2. HTTP: всё остальное обрабатывается как раньше через router
"""

import socket
import threading
from typing import Optional

from http_parser import HttpParser, HttpResponse
from router import create_router
from ws_server import is_ws_upgrade, do_handshake, WsConnection
from ws_handler import run_ws_connection


# ---------------------------------------------------------------------------
# Константы
# ---------------------------------------------------------------------------

BUFFER_SIZE      = 4096
MAX_REQUEST_SIZE = 1 * 1024 * 1024   # 1 МБ
SOCKET_TIMEOUT   = 30.0              # для HTTP; WS держит соединение дольше


# ---------------------------------------------------------------------------
# Глобальный HTTP-роутер
# ---------------------------------------------------------------------------

_router = create_router()


# ---------------------------------------------------------------------------
# Точка входа — одно TCP-соединение
# ---------------------------------------------------------------------------

def handle_connection(conn: socket.socket, addr: tuple) -> None:
    """
    Обрабатывает одно клиентское TCP-соединение.

    Поддерживает HTTP keep-alive: в одном TCP-соединении обрабатываем
    несколько HTTP-запросов подряд (браузер переиспользует соединение
    для загрузки index.html, style.css, api.js, game.js).

    Алгоритм:
      1. Читаем очередной HTTP-запрос.
      2. Если Upgrade: websocket — делаем WS-handshake и запускаем WS-цикл.
      3. Если Connection: close или клиент закрыл соединение — выходим.
      4. Иначе — отвечаем и ждём следующий запрос в том же TCP-соединении.
    """
    client_ip = addr[0]

    try:
        conn.settimeout(SOCKET_TIMEOUT)

        while True:
            raw_data = _receive_full_request(conn)

            # Клиент закрыл соединение или прислал пустой запрос
            if not raw_data:
                break

            try:
                request = HttpParser.parse(raw_data)
            except Exception:
                conn.sendall(HttpResponse.error(400, "Некорректный HTTP-запрос"))
                break

            # ── WebSocket Upgrade ──────────────────────────────────────────
            if is_ws_upgrade(request.headers):
                print(f"[Socket] {client_ip}: WebSocket Upgrade → {request.path}")
                if not do_handshake(conn, request.headers):
                    print(f"[Socket] {client_ip}: WS handshake не удался")
                    break
                # Снимаем таймаут — WS-соединение живёт долго
                conn.settimeout(None)
                ws = WsConnection(conn, addr)
                run_ws_connection(ws)   # блокирует до закрытия соединения
                return   # сокет закрывает WsConnection сам

            # ── Обычный HTTP ───────────────────────────────────────────────
            print(f"[Socket] {client_ip}: {request.method} {request.path}")
            try:
                response = _router.dispatch(request)
                conn.sendall(response)
            except Exception as exc:
                print(f"[Socket] {client_ip}: ошибка обработки — {exc}")
                try:
                    conn.sendall(HttpResponse.error(500, "Внутренняя ошибка сервера"))
                except Exception:
                    pass
                break

            # Если клиент просит закрыть — выходим из цикла
            if request.headers.get("connection", "").lower() == "close":
                break

    except socket.timeout:
        pass   # нормальное завершение keep-alive соединения по таймауту
    except ConnectionResetError:
        pass
    except Exception as exc:
        print(f"[Socket] {client_ip}: неожиданная ошибка — {exc}")
    finally:
        try:
            conn.close()
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Приём данных
# ---------------------------------------------------------------------------

def _receive_full_request(conn: socket.socket) -> Optional[bytes]:
    data       = b""
    header_end = b"\r\n\r\n"

    while header_end not in data:
        chunk = conn.recv(BUFFER_SIZE)
        if not chunk:
            break
        data += chunk
        if len(data) > MAX_REQUEST_SIZE:
            return None

    if header_end not in data:
        return data if data else None

    header_part, _, body_part = data.partition(header_end)
    content_length = _extract_content_length(header_part)

    while len(body_part) < content_length:
        needed = content_length - len(body_part)
        chunk  = conn.recv(min(BUFFER_SIZE, needed))
        if not chunk:
            break
        body_part += chunk

    return header_part + header_end + body_part


def _extract_content_length(header_bytes: bytes) -> int:
    try:
        header_str = header_bytes.decode("utf-8", errors="replace").lower()
        for line in header_str.split("\r\n"):
            if line.startswith("content-length:"):
                return int(line.split(":", 1)[1].strip())
    except (ValueError, IndexError):
        pass
    return 0


# ---------------------------------------------------------------------------
# Запуск потока
# ---------------------------------------------------------------------------

def spawn_connection_thread(conn: socket.socket, addr: tuple) -> threading.Thread:
    thread = threading.Thread(
        target=handle_connection,
        args=(conn, addr),
        daemon=True,
        name=f"client-{addr[0]}:{addr[1]}",
    )
    thread.start()
    return thread
