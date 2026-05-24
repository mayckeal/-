"""
server.py — Точка входа. TCP-сервер «Сапёра»

Отвечает за:
- создание и настройку серверного TCP-сокета
- главный цикл приёма входящих подключений
- передачу каждого соединения в отдельный поток
- корректное завершение по Ctrl+C
"""

import socket
import sys

from socket_handler import spawn_connection_thread
from session_manager import session_manager


# ---------------------------------------------------------------------------
# Конфигурация сервера
# ---------------------------------------------------------------------------

HOST = "0.0.0.0"   # слушаем на всех интерфейсах
PORT = 8080        # порт сервера
BACKLOG = 10       # максимальная очередь ожидающих подключений


# ---------------------------------------------------------------------------
# Главная функция
# ---------------------------------------------------------------------------

def run_server(host: str = HOST, port: int = PORT) -> None:
    """
    Создаёт TCP-сокет, привязывает его к адресу и запускает
    главный цикл приёма подключений.

    Каждое входящее соединение передаётся в отдельный поток
    через spawn_connection_thread() из socket_handler.py.
    """

    # AF_INET  — протокол IPv4
    # SOCK_STREAM — TCP (надёжная передача данных, в отличие от UDP/SOCK_DGRAM)
    server_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)

    # SO_REUSEADDR позволяет немедленно переиспользовать порт после перезапуска.
    # Без этого ОС держит порт в состоянии TIME_WAIT ~60 секунд.
    server_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)

    try:
        server_socket.bind((host, port))
    except OSError as exc:
        print(f"[Server] Не удалось привязать сокет к {host}:{port} — {exc}")
        sys.exit(1)

    server_socket.listen(BACKLOG)
    print(f"[Server] Сервер запущен → http://{host}:{port}")
    print(f"[Server] Для остановки нажмите Ctrl+C\n")

    try:
        while True:
            # accept() блокирует поток до появления нового клиента
            conn, addr = server_socket.accept()
            print(f"[Server] Новое подключение: {addr[0]}:{addr[1]} "
                  f"(активных сессий: {session_manager.active_count()})")

            # Передаём соединение в отдельный поток — главный цикл
            # не блокируется и сразу готов принять следующего клиента
            spawn_connection_thread(conn, addr)

    except KeyboardInterrupt:
        print("\n[Server] Получен сигнал остановки. Завершение работы…")
    finally:
        server_socket.close()
        print("[Server] Сокет закрыт. До свидания!")


# ---------------------------------------------------------------------------
# Точка входа
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    # Можно передать порт как аргумент командной строки:
    #   python server.py 9090
    if len(sys.argv) == 2:
        try:
            PORT = int(sys.argv[1])
        except ValueError:
            print(f"[Server] Некорректный порт: {sys.argv[1]}")
            sys.exit(1)

    run_server(HOST, PORT)
