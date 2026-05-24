"""
room_manager.py — Управление мультиплеерными комнатами
Поддержка 2-4 игроков, рестарт комнаты
"""

import random
import string
import threading
import time
from typing import Optional, Dict, Any, List, Set

from game_logic import GameBoard, GameStatus, DEFAULT_ROWS, DEFAULT_COLS, DEFAULT_MINES


ROOM_TTL    = 7200
MAX_PLAYERS = 4


class RoomPlayer:
    def __init__(self, player_id: str, name: str):
        self.player_id = player_id
        self.name      = name
        self.score     = 0   # очки за текущий раунд
        self.wins      = 0   # победы за всё время в комнате


class Room:
    def __init__(self, room_code: str, rows: int, cols: int, mine_count: int, max_players: int = 2):
        self.room_code          = room_code
        self.rows               = rows
        self.cols               = cols
        self.mine_count         = mine_count
        self.max_players        = max(2, min(max_players, MAX_PLAYERS))
        self.board              = GameBoard(rows, cols, mine_count)
        self.players:           List[RoomPlayer] = []
        self.current_turn_index = 0
        self.created_at         = time.time()
        self.last_active        = time.time()
        self.last_action:       Optional[Dict[str, Any]] = None
        self.round              = 1
        self.creator_id:        str = ""
        self.game_started:      bool = False
        # Голоса за рестарт: set player_id тех, кто нажал «Играть снова»
        self.restart_votes:     Set[str] = set()
        # Игроки, покинувшие комнату после окончания матча
        self.left_players:      List[Dict[str, str]] = []
        # Имя игрока, покинувшего комнату ВО ВРЕМЯ активной игры
        self.abandoned_by:      str = ""
        self.abandoned_at:      float = 0.0

    def touch(self) -> None:
        self.last_active = time.time()

    def is_expired(self) -> bool:
        return (time.time() - self.last_active) > ROOM_TTL

    def is_full(self) -> bool:
        return len(self.players) >= self.max_players

    def is_ready(self) -> bool:
        return self.game_started and len(self.players) >= 2

    def add_player(self, player_id: str, name: str) -> bool:
        if self.is_full():
            return False
        self.players.append(RoomPlayer(player_id, name))
        return True

    def get_player(self, player_id: str) -> Optional[RoomPlayer]:
        for p in self.players:
            if p.player_id == player_id:
                return p
        return None

    def current_player(self) -> Optional[RoomPlayer]:
        if not self.is_ready():
            return None
        return self.players[self.current_turn_index % len(self.players)]

    def next_turn(self) -> None:
        self.current_turn_index = (self.current_turn_index + 1) % len(self.players)

    def is_my_turn(self, player_id: str) -> bool:
        current = self.current_player()
        return current is not None and current.player_id == player_id

    def get_winner(self) -> Optional[RoomPlayer]:
        if not self.players:
            return None
        return max(self.players, key=lambda p: p.score)

    def start_game(self) -> None:
        """Создатель запускает игру — снимаем блокировку ходов."""
        self.game_started  = True
        self.abandoned_by  = ""
        self.abandoned_at  = 0.0
        self.left_players  = []
        self.restart_votes = set()

    def vote_restart(self, player_id: str) -> bool:
        """
        Игрок голосует за рестарт.
        Возвращает True если все проголосовали и рестарт выполнен автоматически.
        """
        if not self.get_player(player_id):
            return False
        self.restart_votes.add(player_id)
        # Если все оставшиеся игроки проголосовали — рестартуем
        if self.restart_votes >= {p.player_id for p in self.players}:
            self._do_restart()
            return True
        return False

    def leave(self, player_id: str) -> bool:
        from game_logic import GameStatus
        player = self.get_player(player_id)
        if not player:
            print(f"[Room.leave] IGNORED: player_id={player_id[:8]} not in room {self.room_code}")
            return False
        print(f"[Room.leave] player={player.name!r} room={self.room_code} "
              f"game_started={self.game_started} board={self.board.status} "
              f"players_before={[p.name for p in self.players]}")
        if self.game_started and self.board.status == GameStatus.ACTIVE:
            # Игрок покинул АКТИВНУЮ игру — комната уходит в abandoned.
            self.abandoned_by = player.name
            self.abandoned_at = time.time()
            self.board.status = GameStatus.ABANDONED
            print(f"[Room.leave] => abandoned_by={self.abandoned_by!r}, board=>ABANDONED")
        elif self.game_started and self.board.status != GameStatus.ACTIVE:
            # Игра уже закончилась (won/lost/abandoned), а игрок уходит
            # с финального экрана — фиксируем, чтобы заблокировать рестарт.
            self.left_players.append({"player_id": player_id, "name": player.name})
            print(f"[Room.leave] => added to left_players (game ended)")
        else:
            # game_started == False — комната в лобби, просто чистый выход.
            # Никаких побочных эффектов: ни abandoned, ни left_players.
            print(f"[Room.leave] => leaving lobby, no side-effects")
        self.players = [p for p in self.players if p.player_id != player_id]
        self.restart_votes.discard(player_id)
        return True

    def reset_to_lobby(self) -> None:
        """Сбрасывает комнату в состояние до начала игры — как будто игра ещё не началась."""
        self.board              = GameBoard(self.rows, self.cols, self.mine_count)
        self.game_started       = False
        self.current_turn_index = 0
        self.last_action        = None
        self.restart_votes      = set()
        self.left_players       = []
        self.abandoned_by       = ""
        self.abandoned_at       = 0.0
        print(f"[Room.reset_to_lobby] room={self.room_code} players={[p.name for p in self.players]}")

    def restart(self) -> None:
        """Публичный рестарт (для обратной совместимости)."""
        self._do_restart()

    def _do_restart(self) -> None:
        """Новое поле, игроки и победы сохраняются."""
        if self.board.status != GameStatus.ACTIVE:
            winner = self.get_winner()
            if winner:
                winner.wins += 1
        self.board              = GameBoard(self.rows, self.cols, self.mine_count)
        self.current_turn_index = 0
        self.last_action        = None
        self.round             += 1
        self.restart_votes      = set()
        self.left_players       = []
        self.abandoned_by       = ""
        self.abandoned_at       = 0.0
        for p in self.players:
            p.score = 0

    def to_dict(self, player_id: str) -> Dict[str, Any]:
        current = self.current_player()
        active_ids = {p.player_id for p in self.players}
        players_data = [
            {
                "player_id":      p.player_id,
                "name":           p.name,
                "score":          p.score,
                "wins":           p.wins,
                "is_me":          p.player_id == player_id,
                "voted_restart":  p.player_id in self.restart_votes,
            }
            for p in self.players
        ]
        return {
            "room_code":      self.room_code,
            "is_ready":       self.is_ready(),
            "is_full":        self.is_full(),
            "max_players":    self.max_players,
            "player_count":   len(self.players),
            "players":        players_data,
            "current_turn":   current.player_id if current else None,
            "is_my_turn":     self.is_my_turn(player_id),
            "state":          self.board.get_client_state(),
            "last_action":    self.last_action,
            "round":          self.round,
            "game_started":   self.game_started,
            "is_creator":     player_id == self.creator_id,
            "restart_votes":  list(self.restart_votes),
            "left_players":   self.left_players,
            "abandoned_by":   self.abandoned_by if self.board.status == GameStatus.ABANDONED else "",
        }


class RoomManager:
    def __init__(self):
        self._rooms: Dict[str, Room] = {}
        self._lock  = threading.RLock()
        self._start_cleanup_thread()

    def _generate_code(self) -> str:
        chars = string.ascii_uppercase + string.digits
        while True:
            code = "".join(random.choices(chars, k=6))
            if code not in self._rooms:
                return code

    def create_room(
        self,
        player_id:   str,
        name:        str,
        rows:        int = DEFAULT_ROWS,
        cols:        int = DEFAULT_COLS,
        mine_count:  int = DEFAULT_MINES,
        max_players: int = 2,
    ) -> str:
        with self._lock:
            code = self._generate_code()
            room = Room(code, rows, cols, mine_count, max_players)
            room.creator_id = player_id
            room.add_player(player_id, name)
            self._rooms[code] = room
        return code

    def join_room(self, room_code: str, player_id: str, name: str) -> Optional[Room]:
        with self._lock:
            room = self._rooms.get(room_code.upper())
            if room is None or room.is_full():
                return None
            if room.get_player(player_id):
                return room
            room.add_player(player_id, name)
            room.touch()
            return room

    def get_room(self, room_code: str) -> Optional[Room]:
        with self._lock:
            return self._rooms.get(room_code.upper())

    def start_room(self, room_code: str, player_id: str) -> Optional[Room]:
        with self._lock:
            room = self._rooms.get(room_code.upper())
            if room is None:
                return None
            if room.creator_id != player_id:
                return None
            if len(room.players) < 2:
                return None
            room.start_game()
            room.touch()
            return room

    def vote_restart(self, room_code: str, player_id: str) -> Optional[Room]:
        with self._lock:
            room = self._rooms.get(room_code.upper())
            if room is None:
                return None
            if not room.get_player(player_id):
                return None
            room.vote_restart(player_id)
            room.touch()
            return room

    def leave_room(self, room_code: str, player_id: str) -> Optional[Room]:
        with self._lock:
            room = self._rooms.get(room_code.upper())
            if room is None:
                return None
            room.leave(player_id)
            room.touch()
            return room

    def restart_room(self, room_code: str, player_id: str) -> Optional[Room]:
        with self._lock:
            room = self._rooms.get(room_code.upper())
            if room is None:
                return None
            if not room.get_player(player_id):
                return None
            room.restart()
            room.touch()
            return room

    def reset_room(self, room_code: str, player_id: str) -> Optional[Room]:
        with self._lock:
            room = self._rooms.get(room_code.upper())
            if room is None:
                return None
            if not room.get_player(player_id):
                return None
            room.reset_to_lobby()
            room.touch()
            return room

    def cleanup_expired(self) -> int:
        with self._lock:
            expired = [c for c, r in self._rooms.items() if r.is_expired()]
            for c in expired:
                del self._rooms[c]
        return len(expired)

    def _start_cleanup_thread(self) -> None:
        def loop():
            while True:
                time.sleep(600)
                removed = self.cleanup_expired()
                if removed:
                    print(f"[RoomManager] Удалено комнат: {removed}")
        threading.Thread(target=loop, daemon=True, name="RoomCleanup").start()


room_manager = RoomManager()
