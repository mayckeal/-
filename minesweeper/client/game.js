/**
 * game.js — Клиентская логика: меню, одиночная игра, мультиплеер (2-4 игрока)
 *
 * Транспорт: WebSocket через api.js
 * Мультиплеер: нет поллинга — обновления приходят как push-события:
 *   waiting_update — изменился состав лобби
 *   game_started   — создатель начал игру
 *   room_update    — ход совершён, состояние изменилось
 */

// ═══════════════════════════════════════════════════════════════════════════
// Навигация
// ═══════════════════════════════════════════════════════════════════════════

function showScreen(id) {
  document.querySelectorAll(".screen").forEach(s => s.classList.remove("active"));
  document.getElementById(id).classList.add("active");
}

// ═══════════════════════════════════════════════════════════════════════════
// ОДИНОЧНАЯ ИГРА
// ═══════════════════════════════════════════════════════════════════════════

const PRESETS = [
  { rows: 9,  cols: 9,  mines: 10 },
  { rows: 16, cols: 16, mines: 40 },
  { rows: 16, cols: 30, mines: 99 },
];

const Solo = {
  sessionId:      null,
  gameStatus:     null,
  timerInterval:  null,
  secondsElapsed: 0,
  preset:         { rows: 9, cols: 9, mines: 10 },
  useCustom:      false,
  dom:            {},

  initDOM() {
    this.dom = {
      board:          document.getElementById("board"),
      mineCount:      document.getElementById("mine-count"),
      timer:          document.getElementById("timer"),
      face:           document.getElementById("status-face"),
      newGameBtn:     document.getElementById("new-game-btn"),
      overlay:        document.getElementById("overlay"),
      overlayTitle:   document.getElementById("overlay-title"),
      overlayMsg:     document.getElementById("overlay-message"),
      overlayBtn:     document.getElementById("overlay-btn"),
      rowsInput:      document.getElementById("input-rows"),
      colsInput:      document.getElementById("input-cols"),
      minesInput:     document.getElementById("input-mines"),
      errorMsg:       document.getElementById("error-msg"),
      backBtn:        document.getElementById("solo-back"),
      customSettings: document.getElementById("custom-settings"),
      gamePanel:      document.querySelector("#screen-solo .game-panel"),
      panelTop:       document.querySelector("#screen-solo .panel-top"),
    };
  },

  bindEvents() {
    this.dom.newGameBtn.addEventListener("click", () => this.startNewGame());
    this.dom.overlayBtn.addEventListener("click", () => this.startNewGame());
    this.dom.backBtn.addEventListener("click", () => { this.stopTimer(); showScreen("screen-menu"); });
    document.getElementById("status-face-btn").addEventListener("click", () => this.startNewGame());

    document.querySelectorAll("#screen-solo .diff-btn").forEach(btn => {
      btn.addEventListener("click", () => {
        document.querySelectorAll("#screen-solo .diff-btn").forEach(b => b.classList.remove("active"));
        btn.classList.add("active");
        if (btn.id === "diff-custom") {
          this.useCustom = true;
          this.dom.customSettings.style.display = "flex";
        } else {
          this.useCustom = false;
          this.dom.customSettings.style.display = "none";
          this.preset = {
            rows:  parseInt(btn.dataset.rows),
            cols:  parseInt(btn.dataset.cols),
            mines: parseInt(btn.dataset.mines),
          };
        }
      });
    });
  },

  getParams() {
    if (this.useCustom) {
      return {
        rows:  parseInt(this.dom.rowsInput.value)  || 9,
        cols:  parseInt(this.dom.colsInput.value)  || 9,
        mines: parseInt(this.dom.minesInput.value) || 10,
      };
    }
    return { ...this.preset };
  },

  resetForMenu() {
    this.stopTimer();
    this.resetTimer();
    this.hideOverlay();
    this.clearError();
    this.sessionId  = null;
    this.gameStatus = null;
    if (this.dom.face)     this.dom.face.textContent = "🙂";
    if (this.dom.board)    { this.dom.board.innerHTML = ""; this.dom.board.style.display = "none"; }
    if (this.dom.panelTop) this.dom.panelTop.style.display = "none";
    this.updateMineCounter(10);
  },

  async startNewGame() {
    const { rows, cols, mines } = this.getParams();
    this.clearError();
    this.dom.face.textContent = "🙂";
    this.stopTimer(); this.resetTimer(); this.hideOverlay();
    try {
      const data = await Api.newGame({ rows, cols, mines });
      this.sessionId  = data.session_id;
      this.gameStatus = data.state.status;
      if (this.dom.panelTop) this.dom.panelTop.style.display = "flex";
      if (this.dom.board)    this.dom.board.style.display = "grid";
      this.renderBoard(data.state);
      this.updateMineCounter(data.state.flags_left);
      this.startTimer();
    } catch (err) {
      this.showError(err.error || "Не удалось создать игру");
    }
  },

  renderBoard(state) {
    this.dom.board.innerHTML = "";
    this.dom.board.style.setProperty("--cols", state.cols);
    this.dom.board.style.setProperty("--rows", state.rows);
    for (let r = 0; r < state.rows; r++) {
      for (let c = 0; c < state.cols; c++) {
        const cell = this.createCell(state.board[r][c]);
        cell.addEventListener("click",       () => this.onLeft(r, c));
        cell.addEventListener("contextmenu", e  => { e.preventDefault(); this.onRight(r, c); });
        this.dom.board.appendChild(cell);
      }
    }
  },

  createCell(cellData) {
    const el = document.createElement("div");
    el.classList.add("cell");
    el.dataset.row = cellData.row;
    el.dataset.col = cellData.col;
    applyCellState(el, cellData);
    return el;
  },

  updateCells(cells) {
    for (const cd of cells) {
      const el = this.dom.board.querySelector(`[data-row="${cd.row}"][data-col="${cd.col}"]`);
      if (el) applyCellState(el, cd);
    }
  },

  async onLeft(row, col) {
    if (this.gameStatus !== "active" || !this.sessionId) return;
    try {
      const data = await Api.openCell(this.sessionId, row, col);
      this.handleMove(data);
    } catch (err) { this.showError(err.error || "Ошибка"); }
  },

  async onRight(row, col) {
    if (this.gameStatus !== "active" || !this.sessionId) return;
    try {
      const data = await Api.flagCell(this.sessionId, row, col);
      this.updateCells([data.state.board[row][col]]);
      this.updateMineCounter(data.result.flags_left);
    } catch (err) { this.showError(err.error || "Ошибка"); }
  },

  handleMove({ result, state }) {
    const changed = [];
    if (result.exploded) changed.push(state.board[result.exploded[0]][result.exploded[1]]);
    for (const [r, c] of result.opened) changed.push(state.board[r][c]);
    if (result.status === "lost") {
      for (let r = 0; r < state.rows; r++)
        for (let c = 0; c < state.cols; c++)
          if (state.board[r][c].value === -1) changed.push(state.board[r][c]);
    }
    this.updateCells(changed);
    this.updateMineCounter(state.flags_left);
    this.gameStatus = result.status;
    if (result.status === "won") {
      this.stopTimer();
      this.dom.face.textContent = "😎";
      this.showOverlay("🎉 Победа!", `Время: ${this.secondsElapsed} сек.`, "Играть снова");
    } else if (result.status === "lost") {
      this.stopTimer();
      this.dom.face.textContent = "😵";
      this.showOverlay("💥 Поражение!", "Вы наступили на мину!", "Попробовать снова");
    }
  },

  updateMineCounter(n) { this.dom.mineCount.textContent = String(n).padStart(3, "0"); },
  startTimer() {
    this.secondsElapsed = 0;
    this.timerInterval  = setInterval(() => {
      this.secondsElapsed = Math.min(this.secondsElapsed + 1, 999);
      this.dom.timer.textContent = String(this.secondsElapsed).padStart(3, "0");
    }, 1000);
  },
  stopTimer()  { clearInterval(this.timerInterval); this.timerInterval = null; },
  resetTimer() { this.secondsElapsed = 0; this.dom.timer.textContent = "000"; },

  showOverlay(title, msg, btn) {
    this.dom.overlayTitle.textContent = title;
    this.dom.overlayMsg.textContent   = msg;
    this.dom.overlayBtn.textContent   = btn;
    this.dom.overlay.classList.add("visible");
  },
  hideOverlay() { this.dom.overlay.classList.remove("visible"); },
  showError(msg) { this.dom.errorMsg.textContent = msg; this.dom.errorMsg.style.display = "block"; },
  clearError()   { this.dom.errorMsg.textContent = "";  this.dom.errorMsg.style.display = "none";  },
};

// ═══════════════════════════════════════════════════════════════════════════
// Общая утилита: применить состояние к DOM-ячейке
// ═══════════════════════════════════════════════════════════════════════════

function applyCellState(el, cellData) {
  el.className = "cell";
  el.textContent = "";
  switch (cellData.state) {
    case "flagged":
      el.classList.add("flagged"); el.textContent = "🚩"; break;
    case "exploded":
      el.classList.add("open", "mine", "exploded"); el.textContent = "💥"; break;
    case "open":
      el.classList.add("open");
      if      (cellData.value === -1) { el.classList.add("mine"); el.textContent = "💣"; }
      else if (cellData.value  >  0)  { el.classList.add(`num-${cellData.value}`); el.textContent = cellData.value; }
      break;
  }
}

// ═══════════════════════════════════════════════════════════════════════════
// МУЛЬТИПЛЕЕР
// ═══════════════════════════════════════════════════════════════════════════

const PLAYER_COLORS = ["#a0c840", "#4488ff", "#ff8844", "#cc44cc"];

const Multi = {
  roomCode:      null,
  playerId:      null,
  timerInterval: null,
  seconds:       0,
  gameOver:      false,
  inActiveGame:  false,
  wasAbandoned:  false,
  maxPlayers:    2,
  isCreator:     false,
  restartVoted:  false,
  mpPreset:      { rows: 9, cols: 9, mines: 10 },
  mpUseCustom:   false,
  dom:           {},

  // ── Обработчики push-событий (храним чтобы можно было отписаться) ──────
  _onWaitingUpdate: null,
  _onGameStarted:   null,
  _onRoomUpdate:    null,

  initDOM() {
    this.dom = {
      createName:      document.getElementById("create-name"),
      createRows:      document.getElementById("create-rows"),
      createCols:      document.getElementById("create-cols"),
      createMines:     document.getElementById("create-mines"),
      btnCreate:       document.getElementById("btn-create-room"),
      joinName:        document.getElementById("join-name"),
      joinCode:        document.getElementById("join-code"),
      btnJoin:         document.getElementById("btn-join-room"),
      menuError:       document.getElementById("mp-menu-error"),
      menuBack:        document.getElementById("multi-menu-back"),
      roomCodeDisp:    document.getElementById("room-code-display"),
      waitingPlayers:  document.getElementById("waiting-players"),
      waitingBack:        document.getElementById("waiting-back"),
      btnStartGame:       document.getElementById("btn-start-game"),
      waitingForCreator:  document.getElementById("waiting-for-creator"),
      scoreboard:      document.getElementById("mp-scoreboard"),
      turnLabel:       document.getElementById("mp-turn-label"),
      roundBadge:      document.getElementById("mp-round-badge"),
      mineCount:       document.getElementById("mp-mine-count"),
      face:            document.getElementById("mp-status-face"),
      mpTimer:         document.getElementById("mp-timer"),
      lastAction:      document.getElementById("mp-last-action"),
      errorMsg:        document.getElementById("mp-error-msg"),
      board:           document.getElementById("mp-board"),
      gameBack:        document.getElementById("mp-game-back"),
      overlay:         document.getElementById("mp-overlay"),
      overlayTitle:    document.getElementById("mp-overlay-title"),
      overlaySubtitle: document.getElementById("mp-overlay-subtitle"),
      finalTable:      document.getElementById("mp-final-table"),
      btnRestart:      document.getElementById("mp-overlay-restart"),
      btnMenu:         document.getElementById("mp-overlay-menu"),
      restartVotes:    document.getElementById("mp-restart-votes"),
      leftNotice:      document.getElementById("mp-left-notice"),
    };
  },

  bindEvents() {
    this.dom.btnCreate.addEventListener("click",   () => this.createRoom());
    this.dom.btnJoin.addEventListener("click",     () => this.joinRoom());
    this.dom.menuBack.addEventListener("click",    () => showScreen("screen-menu"));
    this.dom.waitingBack.addEventListener("click", () => { this.stopAll(); showScreen("screen-multi-menu"); });
    this.dom.btnStartGame.addEventListener("click", () => this.startRoom());
    this.dom.gameBack.addEventListener("click",    () => this.abandonAndGoMenu());
    this.dom.btnMenu.addEventListener("click",     () => this.leaveAndGoMenu());
    this.dom.btnRestart.addEventListener("click",  () => this.voteRestart());

    window.addEventListener("beforeunload", () => {
      if (this.inActiveGame && this.roomCode && this.playerId) {
        // Используем send синхронно — WS ещё открыт в момент выгрузки страницы
        Api.leaveRoom(this.roomCode, this.playerId).catch(() => {});
      }
    });

    this.dom.joinCode.addEventListener("input", e => {
      e.target.value = e.target.value.toUpperCase();
    });

    document.querySelectorAll("#screen-multi-menu .diff-btn").forEach(btn => {
      btn.addEventListener("click", () => {
        document.querySelectorAll("#screen-multi-menu .diff-btn").forEach(b => b.classList.remove("active"));
        btn.classList.add("active");
        const customSettings = document.getElementById("mp-custom-settings");
        if (btn.dataset.custom) {
          this.mpUseCustom = true;
          customSettings.style.display = "flex";
        } else {
          this.mpUseCustom = false;
          customSettings.style.display = "none";
          this.mpPreset = {
            rows:  parseInt(btn.dataset.rows),
            cols:  parseInt(btn.dataset.cols),
            mines: parseInt(btn.dataset.mines),
          };
        }
      });
    });

    document.querySelectorAll(".pc-btn").forEach(btn => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".pc-btn").forEach(b => b.classList.remove("active"));
        btn.classList.add("active");
        this.maxPlayers = parseInt(btn.dataset.count);
      });
    });
  },

  getMpParams() {
    if (this.mpUseCustom) {
      return {
        rows:  parseInt(this.dom.createRows?.value)  || 9,
        cols:  parseInt(this.dom.createCols?.value)  || 9,
        mines: parseInt(this.dom.createMines?.value) || 10,
      };
    }
    return { ...this.mpPreset };
  },

  // ── Подписки на push-события ────────────────────────────────────────────

  _subscribeWaiting() {
    this._unsubscribeAll();

    this._onWaitingUpdate = ({ room }) => {
      if (!room || room.room_code !== this.roomCode) return;
      if (room.left_players && room.left_players.length > 0) {
        this.stopAll();
        this.showMenuError("Игрок покинул комнату. Создайте новую.");
        showScreen("screen-multi-menu");
        return;
      }
      this.updateWaitingUI(room);
    };

    this._onGameStarted = ({ room }) => {
      if (!room || room.room_code !== this.roomCode) return;
      this._unsubscribeAll();
      this.startGame(room);
    };

    Api.on("waiting_update", this._onWaitingUpdate);
    Api.on("game_started",   this._onGameStarted);
  },

  _subscribeGame() {
    this._unsubscribeAll();

    this._onRoomUpdate = ({ room }) => {
      if (!room || room.room_code !== this.roomCode) return;
      if (room.state.status === "abandoned" && !this.gameOver) {
        this.gameOver     = true;
        this.inActiveGame = false;
        this.stopTimer();
        this.showAbandonedOverlay(room.abandoned_by);
        return;
      }
      if (room.state.status !== "active" && !this.gameOver) {
        this.gameOver     = true;
        this.inActiveGame = false;
        this.stopTimer();
        this.showGameOver(room);
        return;
      }
      // Перезапуск случился — все проголосовали
      if (this.gameOver && room.state.status === "active" &&
          room.round > (this._lastRound || 0)) {
        this.gameOver     = false;
        this.inActiveGame = true;
        this.dom.overlay.classList.remove("visible");
        this.dom.face.textContent = "🙂";
        this.resetTimer(); this.startTimer();
      }
      this.applyRoomState(room);
    };

    // Голосование за рестарт тоже приходит как room_update
    Api.on("room_update", this._onRoomUpdate);
  },

  _unsubscribeAll() {
    if (this._onWaitingUpdate) { Api.off("waiting_update", this._onWaitingUpdate); this._onWaitingUpdate = null; }
    if (this._onGameStarted)   { Api.off("game_started",   this._onGameStarted);   this._onGameStarted   = null; }
    if (this._onRoomUpdate)    { Api.off("room_update",    this._onRoomUpdate);    this._onRoomUpdate    = null; }
  },

  // ── Создание / вход ─────────────────────────────────────────────────────

  async createRoom() {
    const name = this.dom.createName.value.trim() || "Игрок 1";
    const { rows, cols, mines } = this.getMpParams();
    this.clearMenuError();
    try {
      const data = await Api.createRoom(name, rows, cols, mines, this.maxPlayers);
      this.roomCode  = data.room_code;
      this.playerId  = data.player_id;
      this.isCreator = true;
      this.dom.roomCodeDisp.textContent = data.room_code;
      showScreen("screen-waiting");
      this.updateWaitingUI(data.room);
      this._subscribeWaiting();
    } catch (err) {
      this.showMenuError(err.error || "Не удалось создать комнату");
    }
  },

  async joinRoom() {
    const name = this.dom.joinName.value.trim() || "Игрок";
    const code = this.dom.joinCode.value.trim().toUpperCase();
    if (!code) { this.showMenuError("Введите код комнаты"); return; }
    this.clearMenuError();
    try {
      const data = await Api.joinRoom(code, name);
      this.roomCode  = code;
      this.playerId  = data.player_id;
      this.isCreator = false;
      if (data.room.game_started) {
        this.startGame(data.room);
      } else {
        this.dom.roomCodeDisp.textContent = code;
        showScreen("screen-waiting");
        this.updateWaitingUI(data.room);
        this._subscribeWaiting();
      }
    } catch (err) {
      this.showMenuError(err.error || "Не удалось войти в комнату");
    }
  },

  updateWaitingUI(room) {
    if (!this.dom.waitingPlayers) return;
    const connected  = room.players.length;
    const maxPlayers = room.max_players;
    this.dom.waitingPlayers.innerHTML =
      room.players.map((p, i) =>
        `<span class="waiting-player" style="color:${PLAYER_COLORS[i]}">${p.name}</span>`
      ).join("") +
      Array(maxPlayers - connected).fill('<span class="waiting-slot">…</span>').join("");

    if (this.isCreator) {
      this.dom.btnStartGame.style.display      = connected >= 2 ? "" : "none";
      this.dom.waitingForCreator.style.display = "none";
    } else {
      this.dom.btnStartGame.style.display      = "none";
      this.dom.waitingForCreator.style.display = "";
    }
  },

  async startRoom() {
    try {
      const data = await Api.startRoom(this.roomCode, this.playerId);
      // Остальные получат push game_started; мы сами тоже переходим в игру
      this._unsubscribeAll();
      this.startGame(data.room);
    } catch (err) {
      this.showMenuError(err.error || "Не удалось начать игру");
    }
  },

  startGame(room) {
    this.gameOver     = false;
    this.inActiveGame = true;
    // Прячем оверлей от прошлой игры (abandoned/победа/проигрыш),
    // иначе он остаётся видимым поверх новой доски.
    this.dom.overlay.classList.remove("visible");
    this.dom.leftNotice.style.display    = "none";
    this.dom.restartVotes.style.display  = "none";
    showScreen("screen-mp-game");
    this.resetTimer(); this.startTimer();
    this._subscribeGame();
    this.applyRoomState(room);
  },

  // ── Ходы ─────────────────────────────────────────────────────────────────

  async onLeft(row, col) {
    if (this.gameOver) return;
    this.clearError();
    try {
      const data = await Api.roomOpenCell(this.roomCode, this.playerId, row, col);
      this.applyRoomState(data.room);
    } catch (err) { this.showError(err.error || "Ошибка хода"); }
  },

  async onRight(row, col) {
    if (this.gameOver) return;
    this.clearError();
    try {
      const data = await Api.roomFlagCell(this.roomCode, this.playerId, row, col);
      this.applyRoomState(data.room);
    } catch (err) { this.showError(err.error || "Ошибка флага"); }
  },

  // ── Рестарт / уход ──────────────────────────────────────────────────────

  async voteRestart() {
    if (this.restartVoted) return;
    this.restartVoted = true;
    this.dom.btnRestart.disabled = true;
    try {
      const data = await Api.voteRestart(this.roomCode, this.playerId);
      // Если рестарт уже случился (все проголосовали) — данные придут через push room_update
      // Но на всякий случай применяем немедленно
      this.updateRestartOverlay(data.room);
    } catch (err) {
      this.restartVoted = false;
      this.dom.btnRestart.disabled = false;
      this.showError(err.error || "Ошибка");
    }
  },

  async abandonAndGoMenu() {
    if (this.inActiveGame) {
      try { await Api.leaveRoom(this.roomCode, this.playerId); } catch { /* не критично */ }
    }
    this.stopAll();
    showScreen("screen-menu");
  },

  async leaveAndGoMenu() {
    if (this.roomCode && this.playerId) {
      if (this.wasAbandoned) {
        // Сначала сбрасываем комнату в лобби, потом выходим из неё
        try { await Api.resetRoom(this.roomCode, this.playerId); } catch { /* не критично */ }
      }
      // Всегда явно выходим из комнаты — иначе ws.room_code на сервере
      // останется установленным и _cleanup вызовет leave_room для новой комнаты
      try { await Api.leaveRoom(this.roomCode, this.playerId); } catch { /* не критично */ }
    }
    this.wasAbandoned = false;
    this.stopAll();
    showScreen("screen-menu");
  },

  updateRestartOverlay(room) {
    if (room.left_players && room.left_players.length > 0) {
      const names = room.left_players.map(p => p.name).join(", ");
      this.dom.leftNotice.textContent   = `❌ ${names} покинул(и) комнату. Новая игра невозможна.`;
      this.dom.leftNotice.style.display  = "";
      this.dom.restartVotes.style.display = "none";
      this.dom.btnRestart.style.display   = "none";
      return;
    }
    const votes = room.restart_votes || [];
    const rows  = room.players.map(p => {
      const voted = votes.includes(p.player_id);
      return `<span class="restart-vote-item ${voted ? "voted" : ""}">${voted ? "✅" : "⏳"} ${p.name}</span>`;
    }).join("");
    this.dom.restartVotes.innerHTML      = rows;
    this.dom.restartVotes.style.display  = "";
    this.dom.leftNotice.style.display    = "none";
  },

  // ── Финальный экран ──────────────────────────────────────────────────────

  showAbandonedOverlay(playerName) {
    this.wasAbandoned = true;
    this.dom.face.textContent            = "😞";
    this.dom.overlayTitle.textContent    = `😔 ${playerName} покинул игру`;
    this.dom.overlaySubtitle.textContent = "Игра завершена досрочно. Продолжить невозможно.";
    this.dom.finalTable.innerHTML        = "";
    this.dom.restartVotes.style.display  = "none";
    this.dom.leftNotice.style.display    = "none";
    this.dom.btnRestart.style.display    = "none";
    this.dom.overlay.classList.add("visible");
  },

  showGameOver(room) {
    const status = room.state.status;
    this.dom.face.textContent = status === "won" ? "😎" : "😵";

    const sorted = [...room.players].sort((a, b) => b.score - a.score);
    const winner = sorted[0];
    const iWon   = winner && winner.is_me;

    if (status === "won") {
      this.dom.overlayTitle.textContent    = iWon ? "🏆 Вы победили!" : `🏆 Победил ${winner.name}!`;
      this.dom.overlaySubtitle.textContent = "Все ячейки открыты!";
    } else {
      this.dom.overlayTitle.textContent    = iWon ? "🥇 Вы лидер!" : `💥 Игра окончена`;
      this.dom.overlaySubtitle.textContent = "Мина взорвалась — побеждает тот, кто открыл больше ячеек";
    }

    this.dom.finalTable.innerHTML = sorted.map((p, i) => {
      const medal  = ["🥇","🥈","🥉",""][Math.min(i, 3)];
      const pIndex = room.players.findIndex(rp => rp.player_id === p.player_id);
      const color  = PLAYER_COLORS[pIndex] || "#888";
      return `
        <div class="mp-final-row ${p.is_me ? "is-me" : ""}" style="--pcolor:${color}">
          <span class="final-medal">${medal}</span>
          <span class="final-name">${p.name}${p.is_me ? " (вы)" : ""}</span>
          <span class="final-score">${p.score} яч.</span>
          <span class="final-wins">🏆 ${p.wins}</span>
        </div>`;
    }).join("");

    this._lastRound = room.round;
    this.restartVoted = false;
    this.dom.btnRestart.disabled        = false;
    this.dom.btnRestart.style.display   = "";
    this.dom.restartVotes.innerHTML     = "";
    this.dom.restartVotes.style.display = "none";
    this.dom.leftNotice.style.display   = "none";
    this.dom.overlay.classList.add("visible");
  },

  // ── Таймер ───────────────────────────────────────────────────────────────

  startTimer() {
    this.seconds = 0;
    this.timerInterval = setInterval(() => {
      this.seconds = Math.min(this.seconds + 1, 999);
      this.dom.mpTimer.textContent = String(this.seconds).padStart(3, "0");
    }, 1000);
  },
  stopTimer()  { clearInterval(this.timerInterval); this.timerInterval = null; },
  resetTimer() { this.seconds = 0; this.dom.mpTimer.textContent = "000"; },

  stopAll() {
    this._unsubscribeAll();
    this.stopTimer();
    // Сбрасываем UI оверлея, чтобы он не «торчал» в следующей комнате
    if (this.dom.overlay) {
      this.dom.overlay.classList.remove("visible");
    }
    if (this.dom.leftNotice)   this.dom.leftNotice.style.display   = "none";
    if (this.dom.restartVotes) this.dom.restartVotes.style.display = "none";
    this.gameOver     = false;
    this.inActiveGame = false;
    this.wasAbandoned = false;
    this.isCreator    = false;
    this.restartVoted = false;
    this._lastRound   = 0;
    this.roomCode     = null;
    this.playerId     = null;
  },

  // ── Применение состояния комнаты ─────────────────────────────────────────

  applyRoomState(room) {
    this.dom.roundBadge.textContent = `Раунд ${room.round}`;
    this.renderScoreboard(room);

    if (room.state.status === "active") {
      this.dom.turnLabel.textContent = room.is_my_turn ? "✅ Ваш ход" : "⏳ Ход соперника";
      this.dom.turnLabel.className   = "mp-turn-indicator " + (room.is_my_turn ? "my-turn" : "their-turn");
    }

    if (room.last_action) {
      const a     = room.last_action;
      const emoji = a.type === "flag" ? "🚩" : (a.exploded ? "💥" : "🔍");
      this.dom.lastAction.textContent = `${emoji} ${a.player}: (${a.row}, ${a.col})`;
    }

    const interactive = room.is_my_turn && room.state.status === "active";
    this.renderBoard(room.state, interactive);
    this.dom.mineCount.textContent = String(room.state.flags_left).padStart(3, "0");

    if (room.state.status === "abandoned" && !this.gameOver) {
      this.gameOver     = true;
      this.inActiveGame = false;
      this.stopTimer();
      this.showAbandonedOverlay(room.abandoned_by);
    } else if (room.state.status !== "active" && !this.gameOver) {
      this.gameOver     = true;
      this.inActiveGame = false;
      this.stopTimer();
      this.showGameOver(room);
    }
  },

  renderScoreboard(room) {
    const sb = this.dom.scoreboard;
    sb.innerHTML = "";
    sb.dataset.count = room.players.length;
    room.players.forEach((p, i) => {
      const card = document.createElement("div");
      card.className = "mp-player-card";
      card.style.setProperty("--pcolor", PLAYER_COLORS[i]);
      if (room.current_turn === p.player_id && room.state.status === "active") {
        card.classList.add("active-player");
      }
      card.innerHTML = `
        <div class="mp-player-name">${p.name}${p.is_me ? " <span class='me-badge'>вы</span>" : ""}</div>
        <div class="mp-player-score">${p.score}</div>
        <div class="mp-player-wins">🏆 ${p.wins}</div>
      `;
      sb.appendChild(card);
    });
  },

  renderBoard(state, interactive) {
    const needed = state.rows * state.cols;
    if (this.dom.board.children.length !== needed) {
      this.dom.board.innerHTML = "";
      this.dom.board.style.setProperty("--cols", state.cols);
      this.dom.board.style.setProperty("--rows", state.rows);
      for (let r = 0; r < state.rows; r++)
        for (let c = 0; c < state.cols; c++) {
          const el = document.createElement("div");
          el.classList.add("cell");
          el.dataset.row = r; el.dataset.col = c;
          this.dom.board.appendChild(el);
        }
    }

    for (let r = 0; r < state.rows; r++)
      for (let c = 0; c < state.cols; c++) {
        const el = this.dom.board.querySelector(`[data-row="${r}"][data-col="${c}"]`);
        if (el) applyCellState(el, state.board[r][c]);
      }

    this.dom.board.onclick = interactive
      ? e => { const el = e.target.closest(".cell"); if (el) this.onLeft(+el.dataset.row, +el.dataset.col); }
      : null;
    this.dom.board.oncontextmenu = interactive
      ? e => { e.preventDefault(); const el = e.target.closest(".cell"); if (el) this.onRight(+el.dataset.row, +el.dataset.col); }
      : e => e.preventDefault();
  },

  showMenuError(msg) { this.dom.menuError.textContent = msg; this.dom.menuError.style.display = "block"; },
  clearMenuError()   { this.dom.menuError.textContent = "";  this.dom.menuError.style.display = "none";  },
  showError(msg)     {
    this.dom.errorMsg.textContent = msg; this.dom.errorMsg.style.display = "block";
    setTimeout(() => this.clearError(), 3000);
  },
  clearError()       { this.dom.errorMsg.textContent = "";  this.dom.errorMsg.style.display = "none";  },
};

// ═══════════════════════════════════════════════════════════════════════════
// Инициализация
// ═══════════════════════════════════════════════════════════════════════════

document.addEventListener("DOMContentLoaded", () => {
  Solo.initDOM();
  Solo.bindEvents();
  Multi.initDOM();
  Multi.bindEvents();

  document.getElementById("btn-solo").addEventListener("click", () => {
    Solo.resetForMenu();
    showScreen("screen-solo");
  });
  document.getElementById("btn-multi").addEventListener("click", () => {
    showScreen("screen-multi-menu");
  });
});
