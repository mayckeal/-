/**
 * api.js — Клиент-серверный транспорт через WebSocket
 *
 * Архитектура:
 *   - Одно постоянное WS-соединение на вкладку (ws://localhost:8080/ws)
 *   - Каждый запрос получает уникальный request_id
 *   - Ответ сервера сопоставляется с запросом по request_id → Promise resolves/rejects
 *   - Push-события (room_update, waiting_update, game_started) раздаются подписчикам
 *
 * Публичный API:
 *   Api.send(action, params)  → Promise<data>
 *   Api.on(eventType, fn)     — подписка на push-событие
 *   Api.off(eventType, fn)    — отписка
 *
 *   Обёртки:
 *   Api.newGame(params), Api.openCell(...), Api.flagCell(...), ...
 *   Api.createRoom(...), Api.joinRoom(...), Api.roomOpenCell(...), ...
 */

const WS_URL = `ws://${location.host}/ws`;

const Api = (() => {

  // ── Состояние соединения ────────────────────────────────────────────────

  let _ws            = null;
  let _ready         = false;
  let _pendingQueue  = [];   // {action, params, resolve, reject, rid} — до открытия
  let _inflight      = {};   // rid → {resolve, reject, timer}
  let _listeners     = {};   // eventType → Set<fn>
  let _reconnectTimer = null;

  const REQUEST_TIMEOUT = 10_000;   // мс до reject по таймауту

  // ── Уникальные ID ───────────────────────────────────────────────────────

  let _ridCounter = 0;
  function _nextRid() {
    return `r${++_ridCounter}_${Date.now()}`;
  }

  // ── Подключение / переподключение ──────────────────────────────────────

  function connect() {
    if (_ws && (_ws.readyState === WebSocket.OPEN ||
                _ws.readyState === WebSocket.CONNECTING)) return;

    _ws = new WebSocket(WS_URL);

    _ws.onopen = () => {
      const isReconnect = _ready === false && Object.keys(_listeners).length > 0;
      _ready = true;
      console.log("[WS] Соединение установлено");
      const queued = _pendingQueue.splice(0);
      queued.forEach(({ action, params, resolve, reject }) => {
        _doSend(action, params, resolve, reject);
      });
      // Уведомляем game.js о переподключении — он переподпишется на события
      if (isReconnect) {
        _dispatch({ type: "ws_reconnected" });
      }
    };

    _ws.onmessage = ({ data }) => {
      let msg;
      try { msg = JSON.parse(data); }
      catch { console.warn("[WS] Некорректный JSON:", data); return; }
      _dispatch(msg);
    };

    _ws.onclose = () => {
      _ready = false;
      console.warn("[WS] Соединение закрыто, переподключение через 2 с...");
      Object.values(_inflight).forEach(({ reject, timer }) => {
        clearTimeout(timer);
        reject({ error: "Соединение разорвано" });
      });
      _inflight = {};
      // Сбрасываем все подписки — после переподключения game.js подпишется заново.
      // Без этого старые обработчики room_update/game_started от предыдущей комнаты
      // продолжают жить и ловят push-события новой комнаты.
      _listeners = {};
      _scheduleReconnect();
    };

    _ws.onerror = (e) => {
      console.error("[WS] Ошибка:", e);
    };
  }

  function _scheduleReconnect() {
    clearTimeout(_reconnectTimer);
    _reconnectTimer = setTimeout(() => {
      console.log("[WS] Попытка переподключения...");
      connect();
    }, 2000);
  }

  // ── Диспетчер входящих сообщений ───────────────────────────────────────

  function _dispatch(msg) {
    // Ответ на запрос
    if (msg.type === "response") {
      const entry = _inflight[msg.request_id];
      if (!entry) return;
      clearTimeout(entry.timer);
      delete _inflight[msg.request_id];
      if (msg.ok) {
        entry.resolve(msg.data);
      } else {
        entry.reject({ error: msg.error || "Ошибка сервера" });
      }
      return;
    }

    // Push-событие — рассылаем подписчикам
    const fns = _listeners[msg.type];
    if (fns) {
      fns.forEach(fn => {
        try { fn(msg); } catch (e) { console.error("[WS] Listener error:", e); }
      });
    }
  }

  // ── Отправка ────────────────────────────────────────────────────────────

  function _doSend(action, params, resolve, reject) {
    const rid = _nextRid();
    const payload = JSON.stringify({ action, request_id: rid, ...params });

    const timer = setTimeout(() => {
      delete _inflight[rid];
      reject({ error: "Таймаут запроса" });
    }, REQUEST_TIMEOUT);

    _inflight[rid] = { resolve, reject, timer };

    try {
      _ws.send(payload);
    } catch (e) {
      clearTimeout(timer);
      delete _inflight[rid];
      reject({ error: "Не удалось отправить запрос" });
    }
  }

  function send(action, params = {}) {
    return new Promise((resolve, reject) => {
      if (_ready && _ws.readyState === WebSocket.OPEN) {
        _doSend(action, params, resolve, reject);
      } else {
        _pendingQueue.push({ action, params, resolve, reject });
        connect();   // инициируем подключение если ещё нет
      }
    });
  }

  // ── Подписки на push-события ────────────────────────────────────────────

  function on(eventType, fn) {
    if (!_listeners[eventType]) _listeners[eventType] = new Set();
    _listeners[eventType].add(fn);
  }

  function off(eventType, fn) {
    _listeners[eventType]?.delete(fn);
  }

  // ── Запускаем соединение сразу ──────────────────────────────────────────
  connect();

  // ── Публичные обёртки ───────────────────────────────────────────────────

  return {
    send, on, off,

    // Одиночная игра
    newGame(params = {})          { return send("new_game", params); },
    getState(sessionId)           { return send("get_state",      { session_id: sessionId }); },
    openCell(sessionId, row, col) { return send("open_cell",      { session_id: sessionId, row, col }); },
    flagCell(sessionId, row, col) { return send("flag_cell",      { session_id: sessionId, row, col }); },
    deleteSession(sessionId)      { return send("delete_session", { session_id: sessionId }); },

    // Мультиплеер
    createRoom(name, rows, cols, mines, maxPlayers = 2) {
      return send("create_room", { name, rows, cols, mines, max_players: maxPlayers });
    },
    joinRoom(roomCode, name) {
      return send("join_room", { room_code: roomCode, name });
    },
    roomState(roomCode, playerId) {
      return send("room_state", { room_code: roomCode, player_id: playerId });
    },
    roomOpenCell(roomCode, playerId, row, col) {
      return send("room_open_cell", { room_code: roomCode, player_id: playerId, row, col });
    },
    roomFlagCell(roomCode, playerId, row, col) {
      return send("room_flag_cell", { room_code: roomCode, player_id: playerId, row, col });
    },
    startRoom(roomCode, playerId) {
      return send("start_room", { room_code: roomCode, player_id: playerId });
    },
    voteRestart(roomCode, playerId) {
      return send("vote_restart", { room_code: roomCode, player_id: playerId });
    },
    leaveRoom(roomCode, playerId) {
      return send("leave_room", { room_code: roomCode, player_id: playerId });
    },
    restartRoom(roomCode, playerId) {
      return send("restart_room", { room_code: roomCode, player_id: playerId });
    },
    resetRoom(roomCode, playerId) {
      return send("reset_room", { room_code: roomCode, player_id: playerId });
    },
  };
})();
