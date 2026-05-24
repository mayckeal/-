"""
router.py — Маршрутизация HTTP-запросов

Одиночная игра:  POST /api/new_game, GET /api/state,
                 POST /api/open_cell, /api/flag_cell, /api/delete_session
Мультиплеер:     POST /api/create_room, /api/join_room, /api/restart_room
                 GET  /api/room_state
                 POST /api/room_open_cell, /api/room_flag_cell
"""

import os
import uuid
from typing import Callable, Dict, Optional, Tuple

from http_parser import HttpRequest, HttpResponse, HTTP_VERSION, CRLF
from session_manager import session_manager
from room_manager import room_manager
from game_logic import DEFAULT_ROWS, DEFAULT_COLS, DEFAULT_MINES


BASE_DIR   = os.path.dirname(os.path.abspath(__file__))
CLIENT_DIR = os.path.join(BASE_DIR, "..", "client")

MIME_TYPES: Dict[str, str] = {
    ".html": "text/html; charset=utf-8",
    ".css":  "text/css; charset=utf-8",
    ".js":   "application/javascript; charset=utf-8",
    ".ico":  "image/x-icon",
    ".png":  "image/png",
}

ENCODING = "utf-8"
Handler  = Callable[[HttpRequest], bytes]


# ---------------------------------------------------------------------------
# Роутер
# ---------------------------------------------------------------------------

class Router:
    def __init__(self) -> None:
        self._routes: Dict[Tuple[str, str], Handler] = {}

    def add_route(self, method: str, path: str, handler: Handler) -> None:
        self._routes[(method.upper(), path)] = handler

    def dispatch(self, request: HttpRequest) -> bytes:
        if request.method == "OPTIONS":
            return HttpResponse.options_response()
        handler = self._routes.get((request.method, request.path))
        if handler is None:
            known_paths = {p for _, p in self._routes.keys()}
            if request.path in known_paths:
                return HttpResponse.error(405, f"Метод {request.method} не разрешён")
            return _serve_static(request)
        try:
            return handler(request)
        except Exception as exc:
            print(f"[Router] Ошибка в обработчике {request.path}: {exc}")
            return HttpResponse.error(500, "Внутренняя ошибка сервера")


# ---------------------------------------------------------------------------
# Вспомогательные функции
# ---------------------------------------------------------------------------

def _get_session_or_404(session_id):
    if not session_id:
        return None, HttpResponse.error(400, "Не передан session_id")
    session = session_manager.get_session(session_id)
    if session is None:
        return None, HttpResponse.error(404, f"Сессия не найдена")
    return session, None


def _require_json_fields(data, *fields):
    if not isinstance(data, dict):
        return HttpResponse.error(400, "Тело запроса должно быть JSON-объектом")
    missing = [f for f in fields if f not in data]
    if missing:
        return HttpResponse.error(400, f"Отсутствуют поля: {', '.join(missing)}")
    return None


def _serve_static(request: HttpRequest) -> bytes:
    rel_path  = request.path.lstrip("/") or "index.html"
    safe_path = os.path.normpath(os.path.join(CLIENT_DIR, rel_path))
    if not safe_path.startswith(os.path.realpath(CLIENT_DIR)):
        return HttpResponse.error(403, "Доступ запрещён")
    if not os.path.isfile(safe_path):
        return HttpResponse.error(404, f"Файл не найден: {request.path}")
    ext       = os.path.splitext(safe_path)[1].lower()
    mime_type = MIME_TYPES.get(ext, "application/octet-stream")
    with open(safe_path, "rb") as f:
        file_bytes = f.read()
    status_line  = f"{HTTP_VERSION} 200 OK"
    header_lines = (
        f"Content-Type: {mime_type}{CRLF}"
        f"Content-Length: {len(file_bytes)}{CRLF}"
        f"Access-Control-Allow-Origin: *{CRLF}"
        f"Cache-Control: no-store{CRLF}"
        f"Connection: keep-alive"
    )
    return (status_line + CRLF + header_lines + CRLF + CRLF).encode(ENCODING) + file_bytes


# ---------------------------------------------------------------------------
# Одиночная игра
# ---------------------------------------------------------------------------

def handle_new_game(request: HttpRequest) -> bytes:
    data  = request.json or {}
    rows  = int(data.get("rows",  DEFAULT_ROWS))
    cols  = int(data.get("cols",  DEFAULT_COLS))
    mines = int(data.get("mines", DEFAULT_MINES))
    if rows < 2 or cols < 2:
        return HttpResponse.error(400, "Размер поля не менее 2×2")
    if mines < 1 or mines >= rows * cols:
        return HttpResponse.error(400, "Недопустимое количество мин")
    session_id = session_manager.create_session(rows=rows, cols=cols, mine_count=mines)
    session    = session_manager.get_session(session_id)
    return HttpResponse.json_response(
        {"session_id": session_id, "state": session.board.get_client_state()},
        status_code=201,
    )


def handle_get_state(request: HttpRequest) -> bytes:
    session_id   = request.query.get("session_id")
    session, err = _get_session_or_404(session_id)
    if err:
        return err
    return HttpResponse.json_response({"state": session.board.get_client_state()})


def handle_open_cell(request: HttpRequest) -> bytes:
    data = request.json
    err  = _require_json_fields(data, "session_id", "row", "col")
    if err:
        return err
    session, err = _get_session_or_404(data["session_id"])
    if err:
        return err
    try:
        row, col = int(data["row"]), int(data["col"])
    except (ValueError, TypeError):
        return HttpResponse.error(400, "row и col должны быть числами")
    try:
        result = session.board.open_cell(row, col)
    except ValueError as exc:
        return HttpResponse.error(400, str(exc))
    result["opened"]  = [list(p) for p in result["opened"]]
    result["status"]  = result["status"].value
    if result["exploded"]:
        result["exploded"] = list(result["exploded"])
    return HttpResponse.json_response({"result": result, "state": session.board.get_client_state()})


def handle_flag_cell(request: HttpRequest) -> bytes:
    data = request.json
    err  = _require_json_fields(data, "session_id", "row", "col")
    if err:
        return err
    session, err = _get_session_or_404(data["session_id"])
    if err:
        return err
    try:
        row, col = int(data["row"]), int(data["col"])
    except (ValueError, TypeError):
        return HttpResponse.error(400, "row и col должны быть числами")
    try:
        result = session.board.toggle_flag(row, col)
    except ValueError as exc:
        return HttpResponse.error(400, str(exc))
    return HttpResponse.json_response({"result": result, "state": session.board.get_client_state()})


def handle_delete_session(request: HttpRequest) -> bytes:
    data = request.json
    err  = _require_json_fields(data, "session_id")
    if err:
        return err
    deleted = session_manager.delete_session(data["session_id"])
    return HttpResponse.json_response({"deleted": deleted})


# ---------------------------------------------------------------------------
# Мультиплеер — вспомогательные
# ---------------------------------------------------------------------------

def _room_or_404(room_code: str):
    room = room_manager.get_room(room_code)
    if room is None:
        return None, HttpResponse.error(404, "Комната не найдена")
    return room, None


def _check_player(room, player_id: str):
    if not room.get_player(player_id):
        return HttpResponse.error(403, "Вы не в этой комнате")
    return None


def _serialize_move(result: dict) -> dict:
    result["opened"]  = [list(p) for p in result["opened"]]
    result["status"]  = result["status"].value
    if result["exploded"]:
        result["exploded"] = list(result["exploded"])
    return result


# ---------------------------------------------------------------------------
# Мультиплеер — эндпоинты
# ---------------------------------------------------------------------------

def handle_create_room(request: HttpRequest) -> bytes:
    """
    POST /api/create_room
    { name, rows?, cols?, mines?, max_players? }
    """
    data        = request.json or {}
    name        = str(data.get("name", "Игрок 1")).strip()[:20] or "Игрок 1"
    rows        = int(data.get("rows",  DEFAULT_ROWS))
    cols        = int(data.get("cols",  DEFAULT_COLS))
    mines       = int(data.get("mines", DEFAULT_MINES))
    max_players = max(2, min(int(data.get("max_players", 2)), 4))

    if rows < 2 or cols < 2:
        return HttpResponse.error(400, "Размер поля не менее 2×2")
    if mines < 1 or mines >= rows * cols:
        return HttpResponse.error(400, "Недопустимое количество мин")

    player_id = str(uuid.uuid4())
    room_code = room_manager.create_room(player_id, name, rows, cols, mines, max_players)
    room      = room_manager.get_room(room_code)
    return HttpResponse.json_response(
        {"room_code": room_code, "player_id": player_id, "room": room.to_dict(player_id)},
        status_code=201,
    )


def handle_join_room(request: HttpRequest) -> bytes:
    """POST /api/join_room  { room_code, name }"""
    data = request.json
    err  = _require_json_fields(data, "room_code", "name")
    if err:
        return err
    name      = str(data["name"]).strip()[:20] or "Игрок"
    player_id = str(uuid.uuid4())
    room      = room_manager.join_room(data["room_code"], player_id, name)
    if room is None:
        return HttpResponse.error(404, "Комната не найдена или уже заполнена")
    return HttpResponse.json_response({"player_id": player_id, "room": room.to_dict(player_id)})


def handle_room_state(request: HttpRequest) -> bytes:
    """GET /api/room_state?room_code=...&player_id=..."""
    room_code = request.query.get("room_code", "").upper()
    player_id = request.query.get("player_id", "")
    room, err = _room_or_404(room_code)
    if err:
        return err
    err = _check_player(room, player_id)
    if err:
        return err
    room.touch()
    d = room.to_dict(player_id)
    if d.get("abandoned_by") or d.get("left_players"):
        print(f"[room_state] room={room_code} "
              f"abandoned_by={d['abandoned_by']!r} "
              f"left_players={d['left_players']} "
              f"board={room.board.status} "
              f"game_started={room.game_started} "
              f"round={room.round} "
              f"players={[p['name'] for p in d['players']]}")
    return HttpResponse.json_response({"room": d})


def handle_room_open_cell(request: HttpRequest) -> bytes:
    """POST /api/room_open_cell  { room_code, player_id, row, col }"""
    data = request.json
    err  = _require_json_fields(data, "room_code", "player_id", "row", "col")
    if err:
        return err

    room, err = _room_or_404(data["room_code"])
    if err:
        return err

    player_id = data["player_id"]
    err = _check_player(room, player_id)
    if err:
        return err
    if not room.is_ready():
        return HttpResponse.error(400, "Ожидаем игроков")
    if not room.is_my_turn(player_id):
        return HttpResponse.error(400, "Сейчас не ваш ход")

    try:
        row, col = int(data["row"]), int(data["col"])
    except (ValueError, TypeError):
        return HttpResponse.error(400, "row и col должны быть числами")

    try:
        result = room.board.open_cell(row, col)
    except ValueError as exc:
        return HttpResponse.error(400, str(exc))

    player = room.get_player(player_id)
    if player:
        player.score += len(result["opened"])

    room.last_action = {
        "type":     "open",
        "player":   player.name if player else "?",
        "row":      row,
        "col":      col,
        "exploded": result["exploded"] is not None,
    }

    if result["status"].value == "active":
        room.next_turn()

    room.touch()
    return HttpResponse.json_response({"result": _serialize_move(result), "room": room.to_dict(player_id)})


def handle_room_flag_cell(request: HttpRequest) -> bytes:
    """POST /api/room_flag_cell  { room_code, player_id, row, col }"""
    data = request.json
    err  = _require_json_fields(data, "room_code", "player_id", "row", "col")
    if err:
        return err

    room, err = _room_or_404(data["room_code"])
    if err:
        return err

    player_id = data["player_id"]
    err = _check_player(room, player_id)
    if err:
        return err
    if not room.is_ready():
        return HttpResponse.error(400, "Ожидаем игроков")
    if not room.is_my_turn(player_id):
        return HttpResponse.error(400, "Сейчас не ваш ход")

    try:
        row, col = int(data["row"]), int(data["col"])
    except (ValueError, TypeError):
        return HttpResponse.error(400, "row и col должны быть числами")

    try:
        result = room.board.toggle_flag(row, col)
    except ValueError as exc:
        return HttpResponse.error(400, str(exc))

    player = room.get_player(player_id)
    room.last_action = {
        "type":   "flag",
        "player": player.name if player else "?",
        "row":    row,
        "col":    col,
        "state":  result["state"],
    }

    room.next_turn()
    room.touch()
    return HttpResponse.json_response({"result": result, "room": room.to_dict(player_id)})


def handle_restart_room(request: HttpRequest) -> bytes:
    """
    POST /api/restart_room  { room_code, player_id }
    Любой игрок в комнате может инициировать рестарт.
    """
    data = request.json
    err  = _require_json_fields(data, "room_code", "player_id")
    if err:
        return err

    room = room_manager.restart_room(data["room_code"], data["player_id"])
    if room is None:
        return HttpResponse.error(404, "Комната не найдена или вы не в ней")

    return HttpResponse.json_response({"room": room.to_dict(data["player_id"])})


def handle_start_room(request: HttpRequest) -> bytes:
    """POST /api/start_room  { room_code, player_id }"""
    data = request.json
    err  = _require_json_fields(data, "room_code", "player_id")
    if err:
        return err
    room = room_manager.start_room(data["room_code"], data["player_id"])
    if room is None:
        return HttpResponse.error(403, "Только создатель комнаты может начать игру, или недостаточно игроков")
    d = room.to_dict(data["player_id"])
    print(f"[start_room] room={data['room_code']} "
          f"players={[p['name'] for p in d['players']]} "
          f"abandoned_by={d['abandoned_by']!r} "
          f"left_players={d['left_players']} "
          f"game_started={d['game_started']} "
          f"board={room.board.status}")
    return HttpResponse.json_response({"room": d})


def handle_vote_restart(request: HttpRequest) -> bytes:
    """POST /api/vote_restart  { room_code, player_id }"""
    data = request.json
    err  = _require_json_fields(data, "room_code", "player_id")
    if err:
        return err
    room = room_manager.vote_restart(data["room_code"], data["player_id"])
    if room is None:
        return HttpResponse.error(404, "Комната не найдена или вы не в ней")
    return HttpResponse.json_response({"room": room.to_dict(data["player_id"])})


def handle_reset_room(request: HttpRequest) -> bytes:
    """POST /api/reset_room  { room_code, player_id }
    Сбрасывает комнату в состояние лобби после того как игрок покинул игру.
    """
    data = request.json
    err  = _require_json_fields(data, "room_code", "player_id")
    if err:
        return err
    room = room_manager.reset_room(data["room_code"], data["player_id"])
    if room is None:
        return HttpResponse.error(404, "Комната не найдена или вы не в ней")
    print(f"[reset_room] room={data['room_code']} players={[p.name for p in room.players]}")
    return HttpResponse.json_response({"ok": True})


def handle_leave_room(request: HttpRequest) -> bytes:
    """POST /api/leave_room  { room_code, player_id }
    Поддерживает sendBeacon (Content-Type: text/plain, тело — JSON).
    """
    import json as _json
    data = request.json
    if data is None and request.body.strip():
        try:
            data = _json.loads(request.body)
        except Exception:
            pass
    err  = _require_json_fields(data, "room_code", "player_id")
    if err:
        return err
    print(f"[leave_room] room={data.get('room_code')} player={data.get('player_id', '')[:8]} "
          f"content-type={request.headers.get('content-type','?')}")
    room = room_manager.leave_room(data["room_code"], data["player_id"])
    if room is None:
        return HttpResponse.error(404, "Комната не найдена")
    return HttpResponse.json_response({"ok": True})


# ---------------------------------------------------------------------------
# Фабрика
# ---------------------------------------------------------------------------

def create_router() -> Router:
    router = Router()

    router.add_route("POST", "/api/new_game",        handle_new_game)
    router.add_route("GET",  "/api/state",            handle_get_state)
    router.add_route("POST", "/api/open_cell",        handle_open_cell)
    router.add_route("POST", "/api/flag_cell",        handle_flag_cell)
    router.add_route("POST", "/api/delete_session",   handle_delete_session)

    router.add_route("POST", "/api/create_room",      handle_create_room)
    router.add_route("POST", "/api/join_room",        handle_join_room)
    router.add_route("GET",  "/api/room_state",       handle_room_state)
    router.add_route("POST", "/api/room_open_cell",   handle_room_open_cell)
    router.add_route("POST", "/api/room_flag_cell",   handle_room_flag_cell)
    router.add_route("POST", "/api/restart_room",     handle_restart_room)
    router.add_route("POST", "/api/start_room",       handle_start_room)
    router.add_route("POST", "/api/vote_restart",     handle_vote_restart)
    router.add_route("POST", "/api/leave_room",       handle_leave_room)
    router.add_route("POST", "/api/reset_room",       handle_reset_room)

    return router
