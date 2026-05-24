"""
http_parser.py — Ручной разбор HTTP-запросов и формирование HTTP-ответов

Отвечает за:
- Парсинг сырых байт TCP-потока в структурированный HttpRequest
- Формирование корректных HTTP/1.1 ответов (HttpResponse)
- Поддержку CORS-заголовков для браузерных запросов
- Обработку JSON-тела запроса/ответа

Реализовано без использования каких-либо HTTP-фреймворков.
"""

import json
from typing import Dict, Optional, Any


# ─────────────────────────────────────────────
#  Константы
# ─────────────────────────────────────────────

HTTP_VERSION  = "HTTP/1.1"
CRLF          = "\r\n"
CRLF_BYTES    = b"\r\n"
HEADER_END    = b"\r\n\r\n"   # маркер конца заголовков

# Стандартные статус-коды
STATUS = {
    200: "OK",
    201: "Created",
    400: "Bad Request",
    404: "Not Found",
    405: "Method Not Allowed",
    500: "Internal Server Error",
}


# ─────────────────────────────────────────────
#  Структура HTTP-запроса
# ─────────────────────────────────────────────

class HttpRequest:
    """
    Разобранный HTTP-запрос.

    Атрибуты:
        method   — HTTP-метод (GET, POST, OPTIONS, …)
        path     — путь без query-string (/api/new_game)
        query    — словарь параметров query-string {"key": "value"}
        headers  — словарь заголовков (имена приведены к нижнему регистру)
        body_raw — тело запроса в виде байт (может быть пустым)
        body     — тело запроса, декодированное как строка UTF-8
        json     — тело запроса, распарсенное как JSON (или None)
    """

    def __init__(self):
        self.method:   str              = ""
        self.path:     str              = ""
        self.query:    Dict[str, str]   = {}
        self.headers:  Dict[str, str]   = {}
        self.body_raw: bytes            = b""
        self.body:     str              = ""
        self.json:     Optional[Any]    = None

    def __repr__(self) -> str:
        return f"<HttpRequest {self.method} {self.path}>"


# ─────────────────────────────────────────────
#  Парсер входящего запроса
# ─────────────────────────────────────────────

class HttpParser:
    """
    Преобразует сырые байты HTTP-запроса в объект HttpRequest.

    Пример использования:
        raw_data = conn.recv(4096)
        request  = HttpParser.parse(raw_data)
        print(request.method, request.path, request.json)
    """

    # Максимальный размер принимаемого запроса (4 МБ)
    MAX_REQUEST_SIZE = 4 * 1024 * 1024

    @staticmethod
    def parse(raw_data: bytes) -> HttpRequest:
        """
        Парсит сырые байты в HttpRequest.

        Структура HTTP/1.1 запроса:
            METHOD /path HTTP/1.1\\r\\n
            Header-Name: value\\r\\n
            ...\\r\\n
            \\r\\n
            <body>

        Выбрасывает ValueError при некорректном формате.
        """
        request = HttpRequest()

        # Разделяем заголовки и тело по двойному CRLF
        if HEADER_END not in raw_data:
            raise ValueError("Некорректный HTTP-запрос: не найден конец заголовков")

        header_part, body_part = raw_data.split(HEADER_END, 1)

        # Декодируем заголовочную часть
        try:
            header_text = header_part.decode("utf-8", errors="replace")
        except Exception as e:
            raise ValueError(f"Ошибка декодирования заголовков: {e}")

        lines = header_text.split("\r\n")
        if not lines:
            raise ValueError("Пустой HTTP-запрос")

        # ── Строка запроса (Request Line) ─────────────────
        # Пример: "GET /api/game_state?session_id=abc HTTP/1.1"
        request_line = lines[0].strip()
        parts = request_line.split(" ", 2)
        if len(parts) < 2:
            raise ValueError(f"Некорректная строка запроса: {request_line!r}")

        request.method = parts[0].upper()

        # Разбираем путь и query-string
        full_path = parts[1]
        if "?" in full_path:
            request.path, query_string = full_path.split("?", 1)
            request.query = HttpParser._parse_query(query_string)
        else:
            request.path = full_path
            request.query = {}

        # ── Заголовки ─────────────────────────────────────
        # Все имена приводим к нижнему регистру для удобства доступа
        for line in lines[1:]:
            if ":" in line:
                name, _, value = line.partition(":")
                request.headers[name.strip().lower()] = value.strip()

        # ── Тело запроса ──────────────────────────────────
        request.body_raw = body_part

        # Обрезаем тело до Content-Length, если указан
        content_length = request.headers.get("content-length")
        if content_length is not None:
            try:
                length = int(content_length)
                request.body_raw = body_part[:length]
            except ValueError:
                pass  # Некорректный Content-Length — используем всё тело

        request.body = request.body_raw.decode("utf-8", errors="replace")

        # Парсим JSON, если Content-Type: application/json
        content_type = request.headers.get("content-type", "")
        if "application/json" in content_type and request.body.strip():
            try:
                request.json = json.loads(request.body)
            except json.JSONDecodeError:
                request.json = None

        return request

    @staticmethod
    def _parse_query(query_string: str) -> Dict[str, str]:
        """
        Разбирает строку вида "key1=val1&key2=val2" в словарь.
        Значения не декодируются из URL-encoding (достаточно для нашего API).
        """
        result = {}
        for pair in query_string.split("&"):
            if "=" in pair:
                key, _, value = pair.partition("=")
                result[key.strip()] = value.strip()
        return result


# ─────────────────────────────────────────────
#  Построитель HTTP-ответа
# ─────────────────────────────────────────────

class HttpResponse:
    """
    Формирует HTTP/1.1 ответ в виде байт для отправки через сокет.

    Пример использования:
        resp = HttpResponse.json_response({"status": "ok"}, status_code=200)
        conn.sendall(resp)

        # Или для ошибки:
        resp = HttpResponse.error(404, "Сессия не найдена")
        conn.sendall(resp)
    """

    # CORS-заголовки — разрешаем запросы от любого источника
    # (необходимо, т.к. клиент и сервер могут быть на разных портах)
    CORS_HEADERS = {
        "Access-Control-Allow-Origin":  "*",
        "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
        "Access-Control-Allow-Headers": "Content-Type",
    }

    @staticmethod
    def build(
        status_code: int,
        body:        str              = "",
        headers:     Dict[str, str]   = None,
        content_type: str             = "application/json; charset=utf-8"
    ) -> bytes:
        """
        Собирает полный HTTP-ответ в виде байт.

        Структура HTTP/1.1 ответа:
            HTTP/1.1 200 OK\\r\\n
            Header-Name: value\\r\\n
            ...\\r\\n
            \\r\\n
            <body>
        """
        status_text   = STATUS.get(status_code, "Unknown")
        body_bytes    = body.encode("utf-8")

        # Базовые заголовки
        response_headers: Dict[str, str] = {
            "Content-Type":   content_type,
            "Content-Length": str(len(body_bytes)),
            "Connection":     "keep-alive",
        }

        # Добавляем CORS
        response_headers.update(HttpResponse.CORS_HEADERS)

        # Добавляем пользовательские заголовки
        if headers:
            response_headers.update(headers)

        # Формируем строку заголовков
        header_lines = CRLF.join(
            f"{name}: {value}"
            for name, value in response_headers.items()
        )

        # Собираем ответ
        response_text = (
            f"{HTTP_VERSION} {status_code} {status_text}{CRLF}"
            f"{header_lines}{CRLF}"
            f"{CRLF}"
        )

        return response_text.encode("utf-8") + body_bytes

    @staticmethod
    def json_response(data: Any, status_code: int = 200) -> bytes:
        """
        Формирует JSON-ответ.

        Параметры:
            data        — любой JSON-сериализуемый объект
            status_code — HTTP-статус (по умолчанию 200)
        """
        body = json.dumps(data, ensure_ascii=False, indent=None)
        return HttpResponse.build(status_code, body)

    @staticmethod
    def error(status_code: int, message: str) -> bytes:
        """
        Формирует JSON-ответ с ошибкой в стандартном формате:
            {"error": "<message>"}
        """
        return HttpResponse.json_response({"error": message}, status_code)

    @staticmethod
    def options_response() -> bytes:
        """
        Ответ на preflight OPTIONS-запрос браузера (CORS).
        Браузер отправляет его перед реальным запросом, чтобы
        проверить, разрешён ли кросс-доменный запрос.
        """
        return HttpResponse.build(200, "", content_type="text/plain")

    @staticmethod
    def file_response(content: bytes, content_type: str) -> bytes:
        """
        Отдаёт статический файл (HTML, CSS, JS).
        Используется для раздачи клиентской части без отдельного веб-сервера.
        """
        body_str = content.decode("utf-8", errors="replace")
        return HttpResponse.build(200, body_str, content_type=content_type)
