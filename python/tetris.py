import queue
import random
import threading
import time
import pygame
import serial

# ================= 基本設定 =================
SERIAL_PORT = "COM8"
SERIAL_BAUD = 115200

COLS, ROWS = 10, 20
CELL = 32
BOARD_W = COLS * CELL
BOARD_H = ROWS * CELL
SIDE_W = 290
MARGIN = 20
WIN_W = MARGIN * 3 + BOARD_W + SIDE_W
WIN_H = MARGIN * 2 + BOARD_H + 34  # 底部留一條即時感測數值列

FPS = 60

# 顏色定義
BG_COLOR = (18, 20, 26)
BOARD_BG = (28, 31, 40)
GRID_COLOR = (42, 46, 58)
PANEL_BG = (28, 31, 40)
TEXT_COLOR = (235, 238, 245)
SUB_TEXT = (155, 165, 185)
ACCENT_OK = (67, 160, 71)
ACCENT_WARN = (229, 57, 53)

SHAPES = {
    "I": [[1, 1, 1, 1]],
    "O": [[1, 1], [1, 1]],
    "T": [[0, 1, 0], [1, 1, 1]],
    "S": [[0, 1, 1], [1, 1, 0]],
    "Z": [[1, 1, 0], [0, 1, 1]],
    "J": [[1, 0, 0], [1, 1, 1]],
    "L": [[0, 0, 1], [1, 1, 1]],
}

SHAPE_COLORS = {
    "I": (0, 210, 225),
    "O": (245, 205, 45),
    "T": (170, 75, 220),
    "S": (70, 205, 95),
    "Z": (235, 70, 75),
    "J": (65, 120, 235),
    "L": (245, 145, 45),
}

GESTURE_LABELS = {
    "L": ("左移 (LEFT)", (30, 136, 229)),
    "R": ("右移 (RIGHT)", (0, 137, 123)),
    "T": ("歪掌旋轉 (ROTATE)", (142, 36, 170)),
    "D": ("握拳快降 (HARD DROP)", (229, 57, 53)),
    "H": ("比耶保留 (HOLD)", (67, 160, 71)),
}


# ================= AMB82-Mini 序列埠讀取執行緒 =================
class SerialController:
    def __init__(self, port: str, baud: int):
        self.port = port
        self.baud = baud
        self.cmd_queue: queue.Queue[str] = queue.Queue()
        self.connected = False
        self.status_msg = f"嘗試連線 {port}..."
        self.latest_telemetry = "等待 AMB82-Mini 感測數值..."
        self._stop_event = threading.Event()
        self._ser = None
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self._thread.start()

    def stop(self):
        self._stop_event.set()
        if self._ser and self._ser.is_open:
            try:
                self._ser.close()
            except Exception:
                pass

    def _run(self):
        try:
            self._ser = serial.Serial(self.port, self.baud, timeout=0.05)
            self.connected = True
            self.status_msg = f"{self.port} 已連線"
        except serial.SerialException:
            self.connected = False
            self.status_msg = f"{self.port} 未連線（鍵盤模式）"
            return

        buf = ""
        while not self._stop_event.is_set():
            try:
                n = self._ser.in_waiting
                data = self._ser.read(n if n > 0 else 1)
                if not data:
                    continue
                buf += data.decode("utf-8", errors="ignore")
                while "\n" in buf:
                    line, buf = buf.split("\n", 1)
                    line = line.strip()
                    if not line:
                        continue
                    self._parse_line(line)
            except serial.SerialException:
                self.connected = False
                self.status_msg = f"{self.port} 連線中斷（鍵盤模式）"
                break

    def _parse_line(self, line: str):
        cmd = None
        if "!CMD:" in line:
            part = line.split("!CMD:", 1)[1].strip()
            if part:
                cmd = part[0]
        elif "[CMD]" in line:
            part = line.split("[CMD]", 1)[1].strip()
            if part:
                cmd = part[0]

        if cmd in GESTURE_LABELS:
            self.cmd_queue.put(cmd)
        elif line.startswith("score="):
            self.latest_telemetry = line


# ================= 俄羅斯方塊核心邏輯 =================
def rotate_cw(matrix):
    return [list(row) for row in zip(*matrix[::-1])]


class Piece:
    def __init__(self, kind: str):
        self.kind = kind
        self.matrix = [row[:] for row in SHAPES[kind]]
        self.color = SHAPE_COLORS[kind]
        self.x = COLS // 2 - len(self.matrix[0]) // 2
        self.y = 0


class TetrisGame:
    def __init__(self):
        self.reset()

    def reset(self):
        self.board = [[None for _ in range(COLS)] for _ in range(ROWS)]
        self.bag = []
        self.next_piece = self._pop_bag()
        self.current = self._pop_bag()
        self.hold_kind = None
        self.hold_used = False
        self.score = 0
        self.lines = 0
        self.level = 1
        self.game_over = False
        self.paused = False
        self.drop_timer = 0.0

    def _pop_bag(self) -> Piece:
        if not self.bag:
            self.bag = list(SHAPES.keys())
            random.shuffle(self.bag)
        return Piece(self.bag.pop())

    def drop_interval(self) -> float:
        # 初期放慢至 0.85 秒/格，隨等級加速（最低 0.15 秒/格）
        return max(0.15, 0.85 - (self.level - 1) * 0.07)

    def valid(self, matrix, x: int, y: int) -> bool:
        for r, row in enumerate(matrix):
            for c, val in enumerate(row):
                if not val:
                    continue
                nx, ny = x + c, y + r
                if nx < 0 or nx >= COLS or ny >= ROWS:
                    return False
                if ny >= 0 and self.board[ny][nx] is not None:
                    return False
        return True

    def move(self, dx: int, dy: int) -> bool:
        if self.game_over or self.paused:
            return False
        if self.valid(self.current.matrix, self.current.x + dx, self.current.y + dy):
            self.current.x += dx
            self.current.y += dy
            return True
        return False

    def rotate(self) -> bool:
        if self.game_over or self.paused:
            return False
        rotated = rotate_cw(self.current.matrix)
        # 基本牆踢（Wall Kick）偏移測試
        for kick_x, kick_y in ((0, 0), (-1, 0), (1, 0), (-2, 0), (2, 0), (0, -1)):
            if self.valid(rotated, self.current.x + kick_x, self.current.y + kick_y):
                self.current.matrix = rotated
                self.current.x += kick_x
                self.current.y += kick_y
                return True
        return False

    def ghost_y(self) -> int:
        gy = self.current.y
        while self.valid(self.current.matrix, self.current.x, gy + 1):
            gy += 1
        return gy

    def hard_drop(self):
        if self.game_over or self.paused:
            return
        dist = 0
        while self.move(0, 1):
            dist += 1
        self.score += dist * 2
        self._lock_piece()

    def hold(self):
        if self.game_over or self.paused or self.hold_used:
            return
        cur_kind = self.current.kind
        if self.hold_kind is None:
            self.hold_kind = cur_kind
            self.current = self.next_piece
            self.next_piece = self._pop_bag()
        else:
            self.current = Piece(self.hold_kind)
            self.hold_kind = cur_kind
        self.hold_used = True
        self.drop_timer = 0.0

    def _lock_piece(self):
        for r, row in enumerate(self.current.matrix):
            for c, val in enumerate(row):
                if val:
                    ny = self.current.y + r
                    nx = self.current.x + c
                    if 0 <= ny < ROWS and 0 <= nx < COLS:
                        self.board[ny][nx] = self.current.color
        self._clear_lines()
        self.current = self.next_piece
        self.next_piece = self._pop_bag()
        self.hold_used = False
        self.drop_timer = 0.0
        if not self.valid(self.current.matrix, self.current.x, self.current.y):
            self.game_over = True

    def _clear_lines(self):
        remaining = [row for row in self.board if any(cell is None for cell in row)]
        cleared = ROWS - len(remaining)
        if cleared > 0:
            for _ in range(cleared):
                remaining.insert(0, [None for _ in range(COLS)])
            self.board = remaining
            self.lines += cleared
            self.level = self.lines // 10 + 1
            score_table = {1: 100, 2: 300, 3: 500, 4: 800}
            self.score += score_table.get(cleared, 800) * self.level

    def update(self, dt: float):
        if self.game_over or self.paused:
            return
        self.drop_timer += dt
        if self.drop_timer >= self.drop_interval():
            self.drop_timer = 0.0
            if not self.move(0, 1):
                self._lock_piece()


# ================= 繪圖輔助函式 =================
def draw_cell(surf, x, y, color, outline_only=False):
    rect = pygame.Rect(x + 1, y + 1, CELL - 2, CELL - 2)
    if outline_only:
        pygame.draw.rect(surf, color, rect, 2, border_radius=4)
    else:
        pygame.draw.rect(surf, color, rect, border_radius=4)
        hi = tuple(min(255, c + 40) for c in color)
        pygame.draw.rect(surf, hi, (x + 3, y + 3, CELL - 6, 4), border_radius=2)


def draw_mini_piece(surf, kind, box_rect):
    if not kind:
        return
    mat = SHAPES[kind]
    color = SHAPE_COLORS[kind]
    mini = 20
    w = len(mat[0]) * mini
    h = len(mat) * mini
    ox = box_rect.centerx - w // 2
    oy = box_rect.centery - h // 2
    for r, row in enumerate(mat):
        for c, val in enumerate(row):
            if val:
                rect = pygame.Rect(ox + c * mini + 1, oy + r * mini + 1, mini - 2, mini - 2)
                pygame.draw.rect(surf, color, rect, border_radius=3)


# ================= 主程式 =================
def main():
    pygame.init()
    screen = pygame.display.set_mode((WIN_W, WIN_H))
    pygame.display.set_caption("AMB82-Mini 手勢俄羅斯方塊（初版測試）")
    clock = pygame.time.Clock()

    # Windows 中文字型（若無則自動退回預設字型）
    font_lg = pygame.font.SysFont("microsoftjhenghei", 22, bold=True)
    font_md = pygame.font.SysFont("microsoftjhenghei", 16, bold=True)
    font_sm = pygame.font.SysFont("microsoftjhenghei", 13)
    font_mono = pygame.font.SysFont("consolas", 13)

    ser_ctrl = SerialController(SERIAL_PORT, SERIAL_BAUD)
    ser_ctrl.start()

    game = TetrisGame()

    last_gesture_text = "待命中（無動作）"
    last_gesture_color = (55, 60, 75)
    last_gesture_time = 0.0
    last_hard_drop_ts = 0.0

    running = True
    try:
        while running:
            dt = clock.tick(FPS) / 1000.0
            now = time.time()

            # 1. 處理鍵盤與視窗事件
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    running = False
                elif event.type == pygame.KEYDOWN:
                    if event.key == pygame.K_ESCAPE:
                        running = False
                    elif event.key == pygame.K_r:
                        game.reset()
                    elif event.key == pygame.K_p:
                        game.paused = not game.paused
                    elif not game.game_over and not game.paused:
                        if event.key == pygame.K_LEFT:
                            game.move(-1, 0)
                        elif event.key == pygame.K_RIGHT:
                            game.move(1, 0)
                        elif event.key == pygame.K_DOWN:
                            if game.move(0, 1):
                                game.score += 1
                        elif event.key == pygame.K_UP:
                            game.rotate()
                        elif event.key == pygame.K_SPACE:
                            game.hard_drop()
                        elif event.key == pygame.K_c:
                            game.hold()

            # 2. 處理 AMB82-Mini 序列埠手勢指令
            while not ser_ctrl.cmd_queue.empty():
                cmd = ser_ctrl.cmd_queue.get_nowait()
                label, color = GESTURE_LABELS[cmd]
                last_gesture_text = label
                last_gesture_color = color
                last_gesture_time = now

                if game.game_over or game.paused:
                    continue

                if cmd == "L":
                    game.move(-1, 0)
                elif cmd == "R":
                    game.move(1, 0)
                elif cmd == "T":
                    game.rotate()
                elif cmd == "D":
                    # 軟體端額外加 350ms 防抖，避免快降連發
                    if now - last_hard_drop_ts > 0.35:
                        game.hard_drop()
                        last_hard_drop_ts = now
                elif cmd == "H":
                    game.hold()

            # 0.6 秒無手勢自動恢復待命顯示
            if now - last_gesture_time > 0.6:
                last_gesture_text = "待命中（無動作）"
                last_gesture_color = (55, 60, 75)

            # 3. 更新遊戲邏輯
            game.update(dt)

            # 4. 繪製畫面
            screen.fill(BG_COLOR)

            # 棋盤底框
            board_rect = pygame.Rect(MARGIN, MARGIN, BOARD_W, BOARD_H)
            pygame.draw.rect(screen, BOARD_BG, board_rect)
            for c in range(COLS + 1):
                x = MARGIN + c * CELL
                pygame.draw.line(screen, GRID_COLOR, (x, MARGIN), (x, MARGIN + BOARD_H))
            for r in range(ROWS + 1):
                y = MARGIN + r * CELL
                pygame.draw.line(screen, GRID_COLOR, (MARGIN, y), (MARGIN + BOARD_W, y))

            # 已鎖定方塊
            for r in range(ROWS):
                for c in range(COLS):
                    color = game.board[r][c]
                    if color is not None:
                        draw_cell(screen, MARGIN + c * CELL, MARGIN + r * CELL, color)

            # 落點預覽（Ghost Piece）與當前方塊
            if not game.game_over:
                gy = game.ghost_y()
                for r, row in enumerate(game.current.matrix):
                    for c, val in enumerate(row):
                        if val:
                            draw_cell(
                                screen,
                                MARGIN + (game.current.x + c) * CELL,
                                MARGIN + (gy + r) * CELL,
                                game.current.color,
                                outline_only=True,
                            )
                for r, row in enumerate(game.current.matrix):
                    for c, val in enumerate(row):
                        if val:
                            draw_cell(
                                screen,
                                MARGIN + (game.current.x + c) * CELL,
                                MARGIN + (game.current.y + r) * CELL,
                                game.current.color,
                            )

            pygame.draw.rect(screen, (90, 98, 120), board_rect, 2)

            # 右側 HUD 面板
            sx = MARGIN * 2 + BOARD_W
            y_cursor = MARGIN

            # HOLD 與 NEXT 框
            box_w = (SIDE_W - 12) // 2
            hold_box = pygame.Rect(sx, y_cursor, box_w, 96)
            next_box = pygame.Rect(sx + box_w + 12, y_cursor, box_w, 96)
            for rect, title, kind in (
                (hold_box, "HOLD (比讚 / C)", game.hold_kind),
                (next_box, "NEXT", game.next_piece.kind),
            ):
                pygame.draw.rect(screen, PANEL_BG, rect, border_radius=8)
                pygame.draw.rect(screen, GRID_COLOR, rect, 1, border_radius=8)
                t = font_sm.render(title, True, SUB_TEXT)
                screen.blit(t, (rect.x + 8, rect.y + 6))
                draw_mini_piece(screen, kind, pygame.Rect(rect.x, rect.y + 22, rect.w, rect.h - 22))
            y_cursor += 110

            # 分數 / 消行 / 等級
            stats_rect = pygame.Rect(sx, y_cursor, SIDE_W, 108)
            pygame.draw.rect(screen, PANEL_BG, stats_rect, border_radius=8)
            pygame.draw.rect(screen, GRID_COLOR, stats_rect, 1, border_radius=8)
            screen.blit(font_md.render(f"分數 SCORE：{game.score}", True, TEXT_COLOR), (sx + 14, y_cursor + 12))
            screen.blit(font_md.render(f"消行 LINES：{game.lines}", True, TEXT_COLOR), (sx + 14, y_cursor + 44))
            screen.blit(font_md.render(f"等級 LEVEL：{game.level}", True, TEXT_COLOR), (sx + 14, y_cursor + 76))
            y_cursor += 122

            # AMB82-Mini 連線與手勢狀態區
            ser_rect = pygame.Rect(sx, y_cursor, SIDE_W, 118)
            pygame.draw.rect(screen, PANEL_BG, ser_rect, border_radius=8)
            pygame.draw.rect(screen, GRID_COLOR, ser_rect, 1, border_radius=8)
            dot_color = ACCENT_OK if ser_ctrl.connected else ACCENT_WARN
            pygame.draw.circle(screen, dot_color, (sx + 18, y_cursor + 20), 6)
            screen.blit(font_sm.render(ser_ctrl.status_msg, True, TEXT_COLOR), (sx + 32, y_cursor + 11))

            badge_rect = pygame.Rect(sx + 12, y_cursor + 44, SIDE_W - 24, 58)
            pygame.draw.rect(screen, last_gesture_color, badge_rect, border_radius=8)
            g_surf = font_md.render(last_gesture_text, True, (255, 255, 255))
            screen.blit(g_surf, g_surf.get_rect(center=badge_rect.center))
            y_cursor += 132

            # 操作對照表
            help_rect = pygame.Rect(sx, y_cursor, SIDE_W, BOARD_H + MARGIN - y_cursor)
            pygame.draw.rect(screen, PANEL_BG, help_rect, border_radius=8)
            pygame.draw.rect(screen, GRID_COLOR, help_rect, 1, border_radius=8)
            help_lines = [
                "【操作對照（手勢 / 鍵盤）】",
                "左移 / 右移：直立張掌左右 / ← →",
                "旋轉方塊：歪斜手掌 / ↑",
                "快速下降：握拳 / Space",
                "保留方塊：比耶 ✌️ / C",
                "加速緩降：↓（鍵盤）",
                "暫停：P ｜ 重開：R ｜ 離開：ESC",
            ]
            for i, line in enumerate(help_lines):
                color = TEXT_COLOR if i == 0 else SUB_TEXT
                screen.blit(font_sm.render(line, True, color), (sx + 12, y_cursor + 10 + i * 23))

            # 底部即時數值條（DEBUG_MODE 1 時顯示 score / x9 / crossZ）
            bar_y = MARGIN + BOARD_H + 8
            tel_surf = font_mono.render(f"AMB82 Telemetry | {ser_ctrl.latest_telemetry}", True, (255, 213, 79))
            screen.blit(tel_surf, (MARGIN, bar_y))

            # 暫停 / 遊戲結束遮罩
            if game.paused or game.game_over:
                overlay = pygame.Surface((BOARD_W, BOARD_H), pygame.SRCALPHA)
                overlay.fill((0, 0, 0, 165))
                screen.blit(overlay, (MARGIN, MARGIN))
                msg = "遊戲結束（按 R 重新開始）" if game.game_over else "已暫停（按 P 繼續）"
                m_surf = font_lg.render(msg, True, (255, 255, 255))
                screen.blit(m_surf, m_surf.get_rect(center=board_rect.center))

            pygame.display.flip()
    finally:
        ser_ctrl.stop()
        pygame.quit()


if __name__ == "__main__":
    main()