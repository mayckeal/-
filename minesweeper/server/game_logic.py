"""
game_logic.py — Игровая логика «Сапёр»

Отвечает за:
- генерацию игрового поля
- расстановку мин
- подсчёт цифр вокруг мин
- алгоритм открытия ячеек (flood-fill)
- проверку условий победы / поражения
"""

import random
from enum import Enum
from typing import List, Tuple, Dict, Any


# ---------------------------------------------------------------------------
# Константы
# ---------------------------------------------------------------------------

DEFAULT_ROWS  = 9
DEFAULT_COLS  = 9
DEFAULT_MINES = 10

MINE = -1  # маркер мины в матрице чисел


# ---------------------------------------------------------------------------
# Вспомогательные типы
# ---------------------------------------------------------------------------

class CellState(str, Enum):
    """Видимое состояние ячейки с точки зрения игрока."""
    HIDDEN   = "hidden"    # закрыта, содержимое неизвестно
    OPEN     = "open"      # открыта
    FLAGGED  = "flagged"   # помечена флагом
    EXPLODED = "exploded"  # мина, на которую наступили


class GameStatus(str, Enum):
    """Статус текущей игровой сессии."""
    ACTIVE    = "active"
    WON       = "won"
    LOST      = "lost"
    ABANDONED = "abandoned"


# ---------------------------------------------------------------------------
# Основной класс
# ---------------------------------------------------------------------------

class GameBoard:
    """
    Представляет одну партию «Сапёра».

    Атрибуты
    --------
    rows, cols : int
        Размеры поля.
    total_mines : int
        Общее количество мин.
    _mines_grid : List[List[int]]
        Скрытая матрица: MINE (-1) или число соседних мин (0–8).
    _cell_state : List[List[CellState]]
        Видимое состояние каждой ячейки.
    status : GameStatus
        Текущий статус игры.
    first_move : bool
        True, пока игрок ещё не сделал ни одного хода.
        Мины расставляются после первого хода, чтобы исключить
        немедленный проигрыш.
    """

    def __init__(
        self,
        rows:  int = DEFAULT_ROWS,
        cols:  int = DEFAULT_COLS,
        mines: int = DEFAULT_MINES,
    ) -> None:
        if mines >= rows * cols:
            raise ValueError("Количество мин не может быть >= числа ячеек")

        self.rows        = rows
        self.cols        = cols
        self.total_mines = mines
        self.status      = GameStatus.ACTIVE
        self.first_move  = True

        # Скрытая матрица заполняется нулями; мины добавим после первого хода
        self._mines_grid: List[List[int]] = [
            [0] * cols for _ in range(rows)
        ]
        # Все ячейки изначально закрыты
        self._cell_state: List[List[CellState]] = [
            [CellState.HIDDEN] * cols for _ in range(rows)
        ]

    # ------------------------------------------------------------------
    # Генерация поля
    # ------------------------------------------------------------------

    def _place_mines(self, safe_row: int, safe_col: int) -> None:
        """
        Случайно расставляет мины, гарантируя, что ячейка
        (safe_row, safe_col) и её соседи останутся свободными
        (стандартное правило: первый клик всегда безопасен).
        """
        safe_zone = set(self._neighbors(safe_row, safe_col))
        safe_zone.add((safe_row, safe_col))

        all_cells = [
            (r, c)
            for r in range(self.rows)
            for c in range(self.cols)
            if (r, c) not in safe_zone
        ]

        # Защита: если мин запрошено больше, чем доступных клеток
        mine_count     = min(self.total_mines, len(all_cells))
        mine_positions = random.sample(all_cells, mine_count)

        for r, c in mine_positions:
            self._mines_grid[r][c] = MINE

        self._calculate_numbers()

    def _calculate_numbers(self) -> None:
        """Для каждой не-минной ячейки считает количество мин-соседей (0–8)."""
        for r in range(self.rows):
            for c in range(self.cols):
                if self._mines_grid[r][c] == MINE:
                    continue
                self._mines_grid[r][c] = sum(
                    1 for nr, nc in self._neighbors(r, c)
                    if self._mines_grid[nr][nc] == MINE
                )

    # ------------------------------------------------------------------
    # Вспомогательные методы
    # ------------------------------------------------------------------

    def _neighbors(self, row: int, col: int) -> List[Tuple[int, int]]:
        """Возвращает список координат всех существующих соседей ячейки."""
        result = []
        for dr in (-1, 0, 1):
            for dc in (-1, 0, 1):
                if dr == 0 and dc == 0:
                    continue
                nr, nc = row + dr, col + dc
                if 0 <= nr < self.rows and 0 <= nc < self.cols:
                    result.append((nr, nc))
        return result

    def _in_bounds(self, row: int, col: int) -> bool:
        """Проверяет, что координаты находятся в пределах поля."""
        return 0 <= row < self.rows and 0 <= col < self.cols

    # ------------------------------------------------------------------
    # Игровые действия
    # ------------------------------------------------------------------

    def open_cell(self, row: int, col: int) -> Dict[str, Any]:
        """
        Открывает ячейку (row, col).

        Возвращает словарь с результатом хода:
          opened   — список открытых ячеек [(row, col), ...]
          status   — новый статус игры
          exploded — координаты взорванной мины или None
        """
        if not self._in_bounds(row, col):
            raise ValueError(f"Координаты ({row}, {col}) за пределами поля")

        result: Dict[str, Any] = {
            "opened":   [],
            "status":   self.status,
            "exploded": None,
        }

        # Игра уже завершена — ходы не принимаем
        if self.status != GameStatus.ACTIVE:
            return result

        state = self._cell_state[row][col]

        # Нельзя открыть уже открытую или помеченную флагом ячейку
        if state in (CellState.OPEN, CellState.FLAGGED):
            return result

        # Первый ход: теперь безопасно расставляем мины
        if self.first_move:
            self._place_mines(row, col)
            self.first_move = False

        # Попали на мину — поражение
        if self._mines_grid[row][col] == MINE:
            self._cell_state[row][col] = CellState.EXPLODED
            self.status       = GameStatus.LOST
            result["exploded"] = (row, col)
            result["status"]   = self.status
            return result

        # Открываем ячейку(и) через BFS flood-fill
        opened         = self._flood_fill(row, col)
        result["opened"] = opened
        result["status"] = self._check_win()
        return result

    def toggle_flag(self, row: int, col: int) -> Dict[str, Any]:
        """
        Ставит или снимает флаг на ячейке (row, col).

        Возвращает словарь:
          row, col   — координаты ячейки
          state      — новое состояние ячейки
          flags_left — сколько флагов ещё можно поставить
        """
        if not self._in_bounds(row, col):
            raise ValueError(f"Координаты ({row}, {col}) за пределами поля")

        if self.status != GameStatus.ACTIVE:
            return {
                "row":        row,
                "col":        col,
                "state":      self._cell_state[row][col].value,
                "flags_left": self._flags_left(),
            }

        state = self._cell_state[row][col]

        if state == CellState.HIDDEN:
            self._cell_state[row][col] = CellState.FLAGGED
        elif state == CellState.FLAGGED:
            self._cell_state[row][col] = CellState.HIDDEN
        # Открытую ячейку флагом не помечаем — игнорируем

        return {
            "row":        row,
            "col":        col,
            "state":      self._cell_state[row][col].value,
            "flags_left": self._flags_left(),
        }

    # ------------------------------------------------------------------
    # Flood-fill (BFS)
    # ------------------------------------------------------------------

    def _flood_fill(self, start_row: int, start_col: int) -> List[Tuple[int, int]]:
        """
        BFS-раскрытие ячеек начиная с (start_row, start_col).

        Правила:
        - Открываем текущую ячейку.
        - Если она пустая (0 соседних мин), добавляем всех скрытых соседей в очередь.
        - Флаги не трогаем.
        """
        opened:  List[Tuple[int, int]] = []
        queue:   List[Tuple[int, int]] = [(start_row, start_col)]
        visited: set                   = {(start_row, start_col)}

        while queue:
            r, c = queue.pop(0)

            if self._cell_state[r][c] == CellState.FLAGGED:
                continue

            self._cell_state[r][c] = CellState.OPEN
            opened.append((r, c))

            # Расширяем фронт только из пустых ячеек
            if self._mines_grid[r][c] == 0:
                for nr, nc in self._neighbors(r, c):
                    if (nr, nc) not in visited and \
                            self._cell_state[nr][nc] == CellState.HIDDEN:
                        visited.add((nr, nc))
                        queue.append((nr, nc))

        return opened

    # ------------------------------------------------------------------
    # Победа / поражение
    # ------------------------------------------------------------------

    def _check_win(self) -> GameStatus:
        """
        Победа — все не-минные ячейки открыты.
        Обновляет self.status и возвращает его.
        """
        for r in range(self.rows):
            for c in range(self.cols):
                if self._mines_grid[r][c] != MINE and \
                        self._cell_state[r][c] != CellState.OPEN:
                    return GameStatus.ACTIVE

        self.status = GameStatus.WON
        return GameStatus.WON

    def _flags_left(self) -> int:
        """Количество доступных флагов = мины − поставленные флаги."""
        placed = sum(
            1
            for r in range(self.rows)
            for c in range(self.cols)
            if self._cell_state[r][c] == CellState.FLAGGED
        )
        return self.total_mines - placed

    # ------------------------------------------------------------------
    # Сериализация состояния для клиента
    # ------------------------------------------------------------------

    def get_client_state(self) -> Dict[str, Any]:
        """
        Возвращает состояние поля, безопасное для отправки клиенту:
        - открытые ячейки содержат числовое значение (0–8)
        - закрытые / помеченные — только своё состояние
        - при проигрыше раскрываются все мины
        """
        board = [
            [self._build_cell_data(r, c) for c in range(self.cols)]
            for r in range(self.rows)
        ]

        return {
            "rows":       self.rows,
            "cols":       self.cols,
            "mines":      self.total_mines,
            "flags_left": self._flags_left(),
            "status":     self.status.value,
            "board":      board,
        }

    def _build_cell_data(self, r: int, c: int) -> Dict[str, Any]:
        """Формирует данные одной ячейки для передачи клиенту."""
        state = self._cell_state[r][c]
        value = self._mines_grid[r][c]

        cell: Dict[str, Any] = {"row": r, "col": c, "state": state.value}

        if state == CellState.OPEN:
            cell["value"] = value  # 0–8

        elif state == CellState.EXPLODED:
            cell["value"] = MINE   # -1

        elif self.status == GameStatus.LOST and value == MINE:
            # При проигрыше показываем все нераскрытые мины
            cell["state"] = CellState.OPEN.value
            cell["value"] = MINE

        return cell
