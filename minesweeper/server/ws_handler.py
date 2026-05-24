"""
ws_handler.py — Обработка WebSocket-сообщений игры

Протокол: JSON-сообщения вида
  { "action": "<name>", "request_id": "<uuid>", ...params }

Ответы:
  { "type": "response", "request_id": "<uuid>", "ok": true/false,
    "data": {...} / "error": "..." }

Push-события (без request_id):
  { "type": "room_update", "room": {...} }   — при ходе другого игрока
  { "type": "waiting_update", "room": {...} } — при изменении состава лобби
"""

import uuid
import json
import threading
from typing import Optional

from ws_server import WsConnection, registry, read_frame, OP_TEXT, OP_PING, OP_CLOSE
from session_manager import session_manager
from room_manager import room_manager
from game_logic import DEFAULT_ROWS, DEFAULT_COLS, DEFAULT_MINES


# ─────────────────────────────────────────────────────────────────────────────
# Вспомогательные
# ─────────────────────────────────────────────────────────────────────────────

def _ok(ws: WsConnection, request_id: Optional[str], data: dict) -> None:
    ws.send_json({"type": "response", "request_id": request_id,
                  "ok": True, "data": data})


def _err(ws: WsConnection, request_id: Optional[str], message: str) -> None:
    ws.send_json({"type": "response", "request_id": request_id,
                  "ok": False, "error": message})


def _serialize_move(result: dict) -> dict:
    result["opened"]  = [list(p) for p in result["opened"]]
    result["status"]  = result["status"].value
    if result["exploded"]:
        result["exploded"] = list(result["exploded"])
    return result


def _push_room_all(room_code: str, event_type: str = "room_update") -> None:
    """
    Рассылает персонализированный снапшот комнаты всем её участникам.
    Каждый получает room.to_dict(player_id) со своими флагами is_me / is_my_turn.
    """
    def build(c: WsConnection) -> dict:
        room = room_manager.get_room(room_code)
        if room is None:
            return {"type": event_type, "room": None}
        return {"type": event_type, "room": room.to_dict(c.player_id)}
    registry.broadcast_room_all(room_code, build)


# ─────────────────────────────────────────────────────────────────────────────
# Одиночная игра
# ─────────────────────────────────────────────────────────────────────────────

def handle_new_game(ws: WsConnection, msg: dict) -> None:
    rid   = msg.get("request_id")
    rows  = int(msg.get("rows",  DEFAULT_ROWS))
    cols  = int(msg.get("cols",  DEFAULT_COLS))
    mines = int(msg.get("mines", DEFAULT_MINES))

    if rows < 2 or cols < 2:
        return _err(ws, rid, "Размер поля не менее 2×2")
    if mines < 1 or mines >= rows * cols:
        return _err(ws, rid, "Недопустимое количество мин")

    # Если у соединения уже была сессия — удаляем
    if ws.session_id:
        session_manager.delete_session(ws.session_id)
        registry.unregister_solo(ws.session_id)

    session_id = session_manager.create_session(rows=rows, cols=cols, mine_count=mines)
    session    = session_manager.get_session(session_id)
    ws.session_id = session_id
    registry.register_solo(session_id, ws)
    _ok(ws, rid, {"session_id": session_id, "state": session.board.get_client_state()})


def handle_get_state(ws: WsConnection, msg: dict) -> None:
    rid        = msg.get("request_id")
    session_id = msg.get("session_id") or ws.session_id
    session    = session_manager.get_session(session_id) if session_id else None
    if session is None:
        return _err(ws, rid, "Сессия не найдена")
    _ok(ws, rid, {"state": session.board.get_client_state()})


def handle_open_cell(ws: WsConnection, msg: dict) -> None:
    rid        = msg.get("request_id")
    session_id = msg.get("session_id") or ws.session_id
    session    = session_manager.get_session(session_id) if session_id else None
    if session is None:
        return _err(ws, rid, "Сессия не найдена")
    try:
        row, col = int(msg["row"]), int(msg["col"])
    except (KeyError, ValueError, TypeError):
        return _err(ws, rid, "row и col должны быть числами")
    try:
        result = session.board.open_cell(row, col)
    except ValueError as e:
        return _err(ws, rid, str(e))
    _ok(ws, rid, {"result": _serialize_move(result),
                  "state":  session.board.get_client_state()})


def handle_flag_cell(ws: WsConnection, msg: dict) -> None:
    rid        = msg.get("request_id")
    session_id = msg.get("session_id") or ws.session_id
    session    = session_manager.get_session(session_id) if session_id else None
    if session is None:
        return _err(ws, rid, "Сессия не найдена")
    try:
        row, col = int(msg["row"]), int(msg["col"])
    except (KeyError, ValueError, TypeError):
        return _err(ws, rid, "row и col должны быть числами")
    try:
        result = session.board.toggle_flag(row, col)
    except ValueError as e:
        return _err(ws, rid, str(e))
    _ok(ws, rid, {"result": result, "state": session.board.get_client_state()})


def handle_delete_session(ws: WsConnection, msg: dict) -> None:
    rid        = msg.get("request_id")
    session_id = msg.get("session_id") or ws.session_id
    if session_id:
        session_manager.delete_session(session_id)
        registry.unregister_solo(session_id)
        if ws.session_id == session_id:
            ws.session_id = None
    _ok(ws, rid, {"deleted": True})


# ─────────────────────────────────────────────────────────────────────────────
# Мультиплеер
# ─────────────────────────────────────────────────────────────────────────────

def handle_create_room(ws: WsConnection, msg: dict) -> None:
    rid         = msg.get("request_id")
    name        = str(msg.get("name", "Игрок 1")).strip()[:20] or "Игрок 1"
    rows        = int(msg.get("rows",  DEFAULT_ROWS))
    cols        = int(msg.get("cols",  DEFAULT_COLS))
    mines       = int(msg.get("mines", DEFAULT_MINES))
    max_players = max(2, min(int(msg.get("max_players", 2)), 4))

    if rows < 2 or cols < 2:
        return _err(ws, rid, "Размер поля не менее 2×2")
    if mines < 1 or mines >= rows * cols:
        return _err(ws, rid, "Недопустимое количество мин")

    player_id = str(uuid.uuid4())
    room_code = room_manager.create_room(player_id, name, rows, cols, mines, max_players)
    room      = room_manager.get_room(room_code)

    ws.player_id = player_id
    ws.room_code = room_code
    registry.register_room(room_code, ws)

    _ok(ws, rid, {"room_code": room_code, "player_id": player_id,
                  "room": room.to_dict(player_id)})


def handle_join_room(ws: WsConnection, msg: dict) -> None:
    rid       = msg.get("request_id")
    room_code = str(msg.get("room_code", "")).upper().strip()
    name      = str(msg.get("name", "Игрок")).strip()[:20] or "Игрок"

    if not room_code:
        return _err(ws, rid, "Укажите код комнаты")

    player_id = str(uuid.uuid4())
    room      = room_manager.join_room(room_code, player_id, name)
    if room is None:
        return _err(ws, rid, "Комната не найдена или уже заполнена")

    ws.player_id = player_id
    ws.room_code = room_code
    registry.register_room(room_code, ws)

    _ok(ws, rid, {"player_id": player_id, "room": room.to_dict(player_id)})

    # Уведомляем остальных участников лобби
    _push_room_all(room_code, "waiting_update")


def handle_room_state(ws: WsConnection, msg: dict) -> None:
    rid       = msg.get("request_id")
    room_code = (msg.get("room_code") or ws.room_code or "").upper()
    player_id = msg.get("player_id") or ws.player_id

    room = room_manager.get_room(room_code) if room_code else None
    if room is None:
        return _err(ws, rid, "Комната не найдена")
    if not room.get_player(player_id):
        return _err(ws, rid, "Вы не в этой комнате")
    room.touch()
    _ok(ws, rid, {"room": room.to_dict(player_id)})


def handle_start_room(ws: WsConnection, msg: dict) -> None:
    rid       = msg.get("request_id")
    room_code = (msg.get("room_code") or ws.room_code or "").upper()
    player_id = msg.get("player_id") or ws.player_id

    room = room_manager.start_room(room_code, player_id)
    if room is None:
        return _err(ws, rid, "Только создатель может начать игру, или недостаточно игроков")

    _ok(ws, rid, {"room": room.to_dict(player_id)})
    # Всем игрокам — push «игра началась»
    _push_room_all(room_code, "game_started")


def handle_room_open_cell(ws: WsConnection, msg: dict) -> None:
    rid       = msg.get("request_id")
    room_code = (msg.get("room_code") or ws.room_code or "").upper()
    player_id = msg.get("player_id") or ws.player_id

    room = room_manager.get_room(room_code) if room_code else None
    if room is None:
        return _err(ws, rid, "Комната не найдена")
    if not room.get_player(player_id):
        return _err(ws, rid, "Вы не в этой комнате")
    if not room.is_ready():
        return _err(ws, rid, "Ожидаем игроков")
    if not room.is_my_turn(player_id):
        return _err(ws, rid, "Сейчас не ваш ход")

    try:
        row, col = int(msg["row"]), int(msg["col"])
    except (KeyError, ValueError, TypeError):
        return _err(ws, rid, "row и col должны быть числами")

    try:
        result = room.board.open_cell(row, col)
    except ValueError as e:
        return _err(ws, rid, str(e))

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

    # Отвечаем ходившему игроку
    _ok(ws, rid, {"result": _serialize_move(result),
                  "room":   room.to_dict(player_id)})

    # Пушим обновление всем остальным
    def build(c: WsConnection) -> dict:
        r = room_manager.get_room(room_code)
        return {"type": "room_update",
                "room": r.to_dict(c.player_id) if r else None}
    registry.broadcast_room_all(room_code, build)


def handle_room_flag_cell(ws: WsConnection, msg: dict) -> None:
    rid       = msg.get("request_id")
    room_code = (msg.get("room_code") or ws.room_code or "").upper()
    player_id = msg.get("player_id") or ws.player_id

    room = room_manager.get_room(room_code) if room_code else None
    if room is None:
        return _err(ws, rid, "Комната не найдена")
    if not room.get_player(player_id):
        return _err(ws, rid, "Вы не в этой комнате")
    if not room.is_ready():
        return _err(ws, rid, "Ожидаем игроков")
    if not room.is_my_turn(player_id):
        return _err(ws, rid, "Сейчас не ваш ход")

    try:
        row, col = int(msg["row"]), int(msg["col"])
    except (KeyError, ValueError, TypeError):
        return _err(ws, rid, "row и col должны быть числами")

    try:
        result = room.board.toggle_flag(row, col)
    except ValueError as e:
        return _err(ws, rid, str(e))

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

    _ok(ws, rid, {"result": result, "room": room.to_dict(player_id)})

    def build(c: WsConnection) -> dict:
        r = room_manager.get_room(room_code)
        return {"type": "room_update",
                "room": r.to_dict(c.player_id) if r else None}
    registry.broadcast_room_all(room_code, build)


def handle_vote_restart(ws: WsConnection, msg: dict) -> None:
    rid       = msg.get("request_id")
    room_code = (msg.get("room_code") or ws.room_code or "").upper()
    player_id = msg.get("player_id") or ws.player_id

    room = room_manager.vote_restart(room_code, player_id)
    if room is None:
        return _err(ws, rid, "Комната не найдена или вы не в ней")

    _ok(ws, rid, {"room": room.to_dict(player_id)})
    _push_room_all(room_code, "room_update")


def handle_leave_room(ws: WsConnection, msg: dict) -> None:
    rid       = msg.get("request_id")
    room_code = (msg.get("room_code") or ws.room_code or "").upper()
    player_id = msg.get("player_id") or ws.player_id

    print(f"[leave_room] msg_room={msg.get('room_code')} ws_room={ws.room_code} "
          f"resolved={room_code} player={player_id}")

    if room_code and player_id:
        room_manager.leave_room(room_code, player_id)
        registry.unregister_room(room_code, ws)
        ws.room_code  = None
        ws.player_id  = None
        _push_room_all(room_code, "room_update")

    _ok(ws, rid, {"ok": True})


def handle_restart_room(ws: WsConnection, msg: dict) -> None:
    rid       = msg.get("request_id")
    room_code = (msg.get("room_code") or ws.room_code or "").upper()
    player_id = msg.get("player_id") or ws.player_id

    room = room_manager.restart_room(room_code, player_id)
    if room is None:
        return _err(ws, rid, "Комната не найдена или вы не в ней")

    _ok(ws, rid, {"room": room.to_dict(player_id)})
    _push_room_all(room_code, "room_update")


def handle_reset_room(ws: WsConnection, msg: dict) -> None:
    rid       = msg.get("request_id")
    room_code = (msg.get("room_code") or ws.room_code or "").upper()
    player_id = msg.get("player_id") or ws.player_id

    room = room_manager.reset_room(room_code, player_id)
    if room is None:
        return _err(ws, rid, "Комната не найдена или вы не в ней")

    _ok(ws, rid, {"ok": True})
    _push_room_all(room_code, "waiting_update")


# ─────────────────────────────────────────────────────────────────────────────
# Диспетчер
# ─────────────────────────────────────────────────────────────────────────────

_HANDLERS = {
    # Solo
    "new_game":        handle_new_game,
    "get_state":       handle_get_state,
    "open_cell":       handle_open_cell,
    "flag_cell":       handle_flag_cell,
    "delete_session":  handle_delete_session,
    # Multiplayer
    "create_room":     handle_create_room,
    "join_room":       handle_join_room,
    "room_state":      handle_room_state,
    "start_room":      handle_start_room,
    "room_open_cell":  handle_room_open_cell,
    "room_flag_cell":  handle_room_flag_cell,
    "vote_restart":    handle_vote_restart,
    "leave_room":      handle_leave_room,
    "restart_room":    handle_restart_room,
    "reset_room":      handle_reset_room,
}


def dispatch(ws: WsConnection, raw_text: str) -> None:
    """Разбирает входящее WS-сообщение и вызывает нужный обработчик."""
    try:
        msg = json.loads(raw_text)
    except json.JSONDecodeError:
        ws.send_json({"type": "error", "error": "Некорректный JSON"})
        return

    action = msg.get("action", "")
    handler = _HANDLERS.get(action)
    if handler is None:
        ws.send_json({"type": "error", "request_id": msg.get("request_id"),
                      "error": f"Неизвестное действие: {action!r}"})
        return

    try:
        handler(ws, msg)
    except Exception as exc:
        print(f"[WsHandler] Ошибка в '{action}': {exc}")
        ws.send_json({"type": "error", "request_id": msg.get("request_id"),
                      "error": "Внутренняя ошибка сервера"})


# ─────────────────────────────────────────────────────────────────────────────
# Главный цикл соединения
# ─────────────────────────────────────────────────────────────────────────────

def run_ws_connection(ws: WsConnection) -> None:
    """
    Читает фреймы в цикле, вызывает dispatch для текстовых сообщений.
    Вызывается в отдельном потоке из socket_handler.
    """
    print(f"[WS] Новое соединение: {ws.addr[0]}:{ws.addr[1]}")
    try:
        while not ws.closed:
            frame = read_frame(ws.conn)
            if frame is None:
                break

            opcode, payload = frame

            if opcode == OP_TEXT:
                try:
                    text = payload.decode("utf-8")
                except UnicodeDecodeError:
                    continue
                dispatch(ws, text)

            elif opcode == OP_PING:
                # Отвечаем pong с тем же payload
                from ws_server import build_frame, OP_PONG
                ws.conn.sendall(build_frame(OP_PONG, payload))

            elif opcode == OP_CLOSE:
                ws.send_close()
                break

    finally:
        _cleanup(ws)
        ws.close()
        print(f"[WS] Соединение закрыто: {ws.addr[0]}:{ws.addr[1]}")


def _cleanup(ws: WsConnection) -> None:
    """Убирает соединение из реестра при разрыве."""
    room_code = ws.room_code
    player_id = ws.player_id
    ws.room_code = None
    ws.player_id = None

    print(f"[_cleanup] room={room_code} player={player_id}")

    if room_code and player_id:
        room = room_manager.get_room(room_code)
        if room and room.get_player(player_id):
            print(f"[_cleanup] calling leave_room room={room_code}")
            room_manager.leave_room(room_code, player_id)
            registry.unregister_room(room_code, ws)
            _push_room_all(room_code, "room_update")
        else:
            print(f"[_cleanup] player already left, skip room={room_code}")
            registry.unregister_room(room_code, ws)

    if ws.session_id:
        registry.unregister_solo(ws.session_id)
