#!/usr/bin/env python3
"""Terminal screensaver with four dynamic quadrants.

Quadrants:
1) IP address octet bar chart (local + simulated remote)
2) Scrolling random filenames
3) Matrix/Zodiac-style symbol rain
4) Dynamic bouncing pentagon rendered via pygame, then mapped to terminal ASCII
"""

from __future__ import annotations

import curses
import math
import os
import random
import signal
import socket
import time
from dataclasses import dataclass
from pathlib import Path
from typing import List, Sequence, Tuple

# Pygame is used for polygon animation in quadrant 4.
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
try:
    import pygame  # type: ignore # noqa: E402
except ModuleNotFoundError:  # pragma: no cover - environment-dependent
    pygame = None


SYMBOLS = "@#$%&*+-=!?/\\|<>[]{}()ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"


@dataclass
class RainDrop:
    x: int
    y: float
    speed: float
    symbol: str


class PolygonRenderer:
    """Renders a dynamic pentagon on an off-screen pygame surface."""

    def __init__(self, width: int, height: int):
        self.width = max(20, width)
        self.height = max(10, height)
        self.enabled = pygame is not None
        self.surface = None
        if self.enabled:
            pygame.init()
            self.surface = pygame.Surface((self.width, self.height))

        self.pos = [self.width // 2, self.height // 2]
        self.vel = [1.4, 1.0]
        self.base_radius = min(self.width, self.height) * 0.25
        self.target_radius = self.base_radius
        self.radius = self.base_radius
        self.color = [20, 180, 200]
        self.target_color = self.color[:]
        self.noise = [1.0 for _ in range(5)]
        self.noise_target = self.noise[:]
        self.last_target_update = 0.0

    def _pick_new_targets(self) -> None:
        self.target_radius = random.uniform(
            min(self.width, self.height) * 0.15,
            min(self.width, self.height) * 0.4,
        )
        self.target_color = [random.randint(50, 255) for _ in range(3)]
        self.noise_target = [random.uniform(0.7, 1.35) for _ in range(5)]
        self.vel[0] += random.uniform(-0.25, 0.25)
        self.vel[1] += random.uniform(-0.25, 0.25)
        self.vel[0] = max(-2.0, min(2.0, self.vel[0]))
        self.vel[1] = max(-2.0, min(2.0, self.vel[1]))

    def _smooth_step(self, current: float, target: float, amount: float) -> float:
        return current + (target - current) * amount

    def update(self, dt: float) -> None:
        now = time.time()
        if now - self.last_target_update > 1.8:
            self._pick_new_targets()
            self.last_target_update = now

        self.radius = self._smooth_step(self.radius, self.target_radius, 0.08)
        self.color = [
            int(self._smooth_step(float(c), float(t), 0.08))
            for c, t in zip(self.color, self.target_color)
        ]
        self.noise = [
            self._smooth_step(c, t, 0.07) for c, t in zip(self.noise, self.noise_target)
        ]

        self.pos[0] += self.vel[0] * (dt * 60)
        self.pos[1] += self.vel[1] * (dt * 60)

        margin = self.radius * 1.25
        if self.pos[0] < margin or self.pos[0] > self.width - margin:
            self.vel[0] *= -1
            self.pos[0] = max(margin, min(self.width - margin, self.pos[0]))
        if self.pos[1] < margin or self.pos[1] > self.height - margin:
            self.vel[1] *= -1
            self.pos[1] = max(margin, min(self.height - margin, self.pos[1]))

    def draw_ascii(self) -> List[str]:
        if not self.enabled or self.surface is None:
            return [" " * self.width for _ in range(self.height)]
        self.surface.fill((8, 8, 16))
        points = []
        for i in range(5):
            angle = (2 * math.pi * i / 5.0) - math.pi / 2
            r = self.radius * self.noise[i]
            x = int(self.pos[0] + math.cos(angle) * r)
            y = int(self.pos[1] + math.sin(angle) * r)
            points.append((x, y))

        pygame.draw.polygon(self.surface, tuple(self.color), points)
        pygame.draw.polygon(self.surface, (250, 250, 250), points, width=1)

        arr = pygame.surfarray.array3d(self.surface)
        chars = " .:-=+*#%@"
        lines: List[str] = []
        for y in range(self.height):
            row = []
            for x in range(self.width):
                r, g, b = arr[x][y]
                lum = int(0.2126 * r + 0.7152 * g + 0.0722 * b)
                idx = min(len(chars) - 1, lum * (len(chars) - 1) // 255)
                row.append(chars[idx])
            lines.append("".join(row))
        return lines


class ScreenSaver:
    def __init__(self, stdscr: curses.window, root_dir: str):
        self.stdscr = stdscr
        self.root_dir = Path(root_dir).expanduser()

        curses.curs_set(0)
        curses.noecho()
        curses.cbreak()
        self.stdscr.nodelay(True)
        self.stdscr.keypad(True)

        if curses.has_colors():
            curses.start_color()
            curses.use_default_colors()
            for idx in range(1, min(curses.COLORS, 16)):
                curses.init_pair(idx, idx, -1)

        self.last_local_ip = "0.0.0.0"
        self.remote_ip = self._random_ip()
        self.last_ip_update = 0.0

        self.file_names = self._load_filenames()
        self.scroll_items = self._build_scroll_items()
        self.scroll_x = 0.0
        self.scroll_speed = random.uniform(8, 24)
        self.file_reload_time = time.time()

        self.raindrops: List[RainDrop] = []
        self.last_spawn = 0.0

        self.polygon: PolygonRenderer | None = None

    def _safe_addstr(
        self,
        y: int,
        x: int,
        text: str,
        color_pair: int = 0,
        max_width: int | None = None,
    ) -> None:
        if max_width is not None:
            text = text[: max(0, max_width)]
        if not text:
            return
        try:
            if color_pair > 0:
                self.stdscr.addstr(y, x, text, curses.color_pair(color_pair))
            else:
                self.stdscr.addstr(y, x, text)
        except curses.error:
            pass

    def _random_ip(self) -> str:
        return ".".join(str(random.randint(1, 254)) for _ in range(4))

    def _get_local_ip(self) -> str:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect(("8.8.8.8", 80))
            ip = sock.getsockname()[0]
        except OSError:
            ip = "127.0.0.1"
        finally:
            sock.close()
        return ip

    def _load_filenames(self, limit: int = 250) -> List[str]:
        if not self.root_dir.exists():
            return ["<directory-not-found>"]

        files: List[str] = []
        for p in self.root_dir.iterdir():
            if p.name.startswith("."):
                continue
            if p.is_file():
                files.append(p.name)
            elif p.is_dir():
                files.append(p.name + "/")
        if not files:
            files = ["<no-visible-files>"]
        random.shuffle(files)
        return files[:limit]

    def _build_scroll_items(self) -> List[Tuple[str, int]]:
        palette = [1, 2, 3, 4, 5, 6, 7]
        items: List[Tuple[str, int]] = []
        for name in self.file_names:
            color = random.choice(palette) if curses.has_colors() else 0
            items.append((f" {name}   ", color))
        return items

    def _draw_borders(self, h: int, w: int) -> Tuple[int, int]:
        mid_y = h // 2
        mid_x = w // 2

        for x in range(w):
            self._safe_addstr(mid_y, x, "─")
        for y in range(h):
            self._safe_addstr(y, mid_x, "│")
        self._safe_addstr(mid_y, mid_x, "┼")

        self._safe_addstr(0, 2, "Q1: IP BAR CHART", 2)
        self._safe_addstr(0, mid_x + 2, "Q2: SCROLLING FILES", 3)
        self._safe_addstr(mid_y + 1, 2, "Q3: ZODIAC MATRIX", 4)
        self._safe_addstr(mid_y + 1, mid_x + 2, "Q4: PYGAME PENTAGON", 5)

        return mid_y, mid_x

    def _draw_ip_bars(self, top: int, left: int, height: int, width: int) -> None:
        now = time.time()
        if now - self.last_ip_update > 2.0:
            self.last_local_ip = self._get_local_ip()
            self.remote_ip = self._random_ip()
            self.last_ip_update = now

        self._safe_addstr(top, left, f"Local:  {self.last_local_ip}", 2, width - 1)
        self._safe_addstr(top + 1, left, f"Remote: {self.remote_ip}", 6, width - 1)

        chart_top = top + 3
        chart_h = max(3, height - 4)
        octets = [int(x) for x in self.last_local_ip.split(".")[:4]] + [
            int(x) for x in self.remote_ip.split(".")[:4]
        ]
        labels = ["L1", "L2", "L3", "L4", "R1", "R2", "R3", "R4"]
        if width < 18:
            return
        gap = max(1, width // (len(octets) * 2))
        bar_w = max(1, gap)
        x = left
        for idx, val in enumerate(octets):
            bar_h = max(1, int((val / 255.0) * chart_h))
            color = 2 if idx < 4 else 6
            for dy in range(bar_h):
                self._safe_addstr(
                    chart_top + chart_h - dy,
                    x,
                    "█" * bar_w,
                    color,
                    width - (x - left),
                )
            self._safe_addstr(chart_top + chart_h + 1, x, labels[idx], color)
            x += bar_w + gap
            if x >= left + width - 2:
                break

    def _draw_scroller(self, top: int, left: int, height: int, width: int, dt: float) -> None:
        if time.time() - self.file_reload_time > 10:
            self.file_names = self._load_filenames()
            self.scroll_items = self._build_scroll_items()
            self.file_reload_time = time.time()

        if not self.scroll_items:
            return

        self.scroll_x += self.scroll_speed * dt
        total_len = sum(len(t) for t, _ in self.scroll_items)
        if total_len <= 0:
            return
        if self.scroll_x > total_len:
            self.scroll_x = 0
            self.scroll_speed = random.uniform(8, 24)
            random.shuffle(self.scroll_items)

        line_y = top + max(1, height // 2)
        offset = int(self.scroll_x)

        built = []
        colors = []
        while len("".join(built)) < width + offset + 5:
            for text, color in self.scroll_items:
                built.append(text)
                colors.extend([color] * len(text))
                if len(colors) >= width + offset + 5:
                    break

        strip = "".join(built)
        view = strip[offset : offset + width - 1]
        for i, ch in enumerate(view):
            c = colors[offset + i] if offset + i < len(colors) else 0
            self._safe_addstr(line_y, left + i, ch, c)

        self._safe_addstr(top, left, f"dir: {str(self.root_dir)}", 3, width - 1)
        self._safe_addstr(top + 1, left, f"speed: {self.scroll_speed:0.1f}", 3, width - 1)

    def _update_raindrops(self, top: int, left: int, height: int, width: int, dt: float) -> None:
        now = time.time()
        spawn_rate = max(0.02, 0.18 - min(0.14, width * 0.002))
        if now - self.last_spawn > spawn_rate:
            self.last_spawn = now
            for _ in range(random.randint(1, 3)):
                self.raindrops.append(
                    RainDrop(
                        x=random.randint(0, max(0, width - 2)),
                        y=0.0,
                        speed=random.uniform(6.0, 22.0),
                        symbol=random.choice(SYMBOLS),
                    )
                )

        new_drops: List[RainDrop] = []
        for drop in self.raindrops:
            drop.y += drop.speed * dt
            if int(drop.y) < height - 1:
                new_drops.append(drop)
                color = random.choice([2, 4, 6, 7]) if curses.has_colors() else 0
                self._safe_addstr(top + int(drop.y), left + drop.x, drop.symbol, color)
                if random.random() < 0.1 and int(drop.y) > 0:
                    self._safe_addstr(top + int(drop.y) - 1, left + drop.x, ".", 0)
        self.raindrops = new_drops

    def _draw_polygon(self, top: int, left: int, height: int, width: int, dt: float) -> None:
        if self.polygon is None or self.polygon.width != width - 1 or self.polygon.height != height - 1:
            self.polygon = PolygonRenderer(max(8, width - 1), max(4, height - 1))

        self.polygon.update(dt)
        lines = self.polygon.draw_ascii()
        for y, line in enumerate(lines[: height - 1]):
            self._safe_addstr(top + y, left, line[: width - 1], 5)

    def run(self) -> None:
        last = time.time()
        while True:
            now = time.time()
            dt = min(0.1, now - last)
            last = now

            self.stdscr.erase()
            h, w = self.stdscr.getmaxyx()
            if h < 20 or w < 60:
                self._safe_addstr(0, 0, "Please enlarge terminal to at least 60x20.")
                self.stdscr.refresh()
                time.sleep(0.1)
                continue

            mid_y, mid_x = self._draw_borders(h, w)

            q1_top, q1_left, q1_h, q1_w = 1, 1, mid_y - 2, mid_x - 2
            q2_top, q2_left, q2_h, q2_w = 1, mid_x + 1, mid_y - 2, w - mid_x - 2
            q3_top, q3_left, q3_h, q3_w = mid_y + 2, 1, h - mid_y - 3, mid_x - 2
            q4_top, q4_left, q4_h, q4_w = mid_y + 2, mid_x + 1, h - mid_y - 3, w - mid_x - 2

            self._draw_ip_bars(q1_top, q1_left, q1_h, q1_w)
            self._draw_scroller(q2_top, q2_left, q2_h, q2_w, dt)
            self._update_raindrops(q3_top, q3_left, q3_h, q3_w, dt)
            self._draw_polygon(q4_top, q4_left, q4_h, q4_w, dt)

            self._safe_addstr(h - 1, 2, "Ctrl+C to exit", 1)

            self.stdscr.refresh()
            ch = self.stdscr.getch()
            if ch in (ord("q"), ord("Q")):
                break
            time.sleep(0.03)


def _run(stdscr: curses.window, root_dir: str) -> None:
    saver = ScreenSaver(stdscr, root_dir)
    saver.run()


def main() -> None:
    home = str(Path.home())

    def _sigint_handler(_signum: int, _frame: object) -> None:
        raise KeyboardInterrupt

    signal.signal(signal.SIGINT, _sigint_handler)

    try:
        curses.wrapper(lambda stdscr: _run(stdscr, home))
    except KeyboardInterrupt:
        pass
    finally:
        if pygame is not None:
            pygame.quit()


if __name__ == "__main__":
    main()
