"""
session_manager.py — Управление игровыми сессиями
"""

import uuid
import threading
import time
from typing import Optional, Dict, Any

from game_logic import GameBoard, GameStatus


SESSION_TTL   = 3600
DEFAULT_ROWS  = 9
DEFAULT_COLS  = 9
DEFAULT_MINES = 10


class Session:
    def __init__(self, session_id: str, rows: int, cols: int, mine_count: int):
        self.session_id  = session_id
        self.board       = GameBoard(rows, cols, mine_count)
        self.created_at  = time.time()
        self.last_active = time.time()

    def touch(self) -> None:
        self.last_active = time.time()

    def is_expired(self) -> bool:
        return (time.time() - self.last_active) > SESSION_TTL

    def to_dict(self) -> Dict[str, Any]:
        return {
            "session_id":  self.session_id,
            "status":      self.board.status,
            "created_at":  self.created_at,
            "last_active": self.last_active,
            "rows":        self.board.rows,
            "cols":        self.board.cols,
            "mine_count":  self.board.total_mines,
        }


class SessionManager:
    def __init__(self):
        self._sessions: Dict[str, Session] = {}
        self._lock = threading.RLock()
        self._start_cleanup_thread()

    def create_session(
        self,
        rows:       int = DEFAULT_ROWS,
        cols:       int = DEFAULT_COLS,
        mine_count: int = DEFAULT_MINES
    ) -> str:
        session_id = str(uuid.uuid4())
        session    = Session(session_id, rows, cols, mine_count)
        with self._lock:
            self._sessions[session_id] = session
        return session_id

    def get_session(self, session_id: str) -> Optional[Session]:
        with self._lock:
            session = self._sessions.get(session_id)
            if session is None:
                return None
            if session.is_expired():
                del self._sessions[session_id]
                return None
            session.touch()
            return session

    def delete_session(self, session_id: str) -> bool:
        with self._lock:
            if session_id in self._sessions:
                del self._sessions[session_id]
                return True
            return False

    def session_exists(self, session_id: str) -> bool:
        with self._lock:
            return session_id in self._sessions

    def cleanup_expired(self) -> int:
        with self._lock:
            expired = [
                sid for sid, session in self._sessions.items()
                if session.is_expired()
            ]
            for sid in expired:
                del self._sessions[sid]
        return len(expired)

    def _start_cleanup_thread(self) -> None:
        def cleanup_loop():
            while True:
                time.sleep(600)
                removed = self.cleanup_expired()
                if removed > 0:
                    print(f"[SessionManager] Удалено устаревших сессий: {removed}")

        thread = threading.Thread(target=cleanup_loop, daemon=True, name="SessionCleanup")
        thread.start()

    def active_count(self) -> int:
        with self._lock:
            return len(self._sessions)

    def stats(self) -> Dict[str, Any]:
        with self._lock:
            total  = len(self._sessions)
            active = sum(
                1 for s in self._sessions.values()
                if s.board.status == GameStatus.ACTIVE
            )
            return {
                "total_sessions": total,
                "active_games":   active,
                "finished_games": total - active,
            }


session_manager = SessionManager()
