"""Panda-Gem Mining-v2Python 1.1 | BotWithUs V2 for Windows.

Start logged in near a bank, with a pickaxe equipped or on your tool belt.
Unlock Burthorpe for banking and Al Kharid for lodestone or power mode.
Put your gem bag and chosen teleport item on an action bar before starting.
Power mode fills the bag first, then drops overflow, cutting when possible.
Start with no loose
sapphires, emeralds or rubies. The other modes bank these gems uncut.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from collections import deque
import math
import random
import re
import sys
import threading
import time

from botwithus.api import (BotScript, EntityDefs, Lodestone, SceneObjects, Skill,
                           StopRequested, Tile, component_click, item_name,
                           object_action, script_manifest)
from botwithus.api.banking import BACKPACK_COMPONENT, COMPONENT_REFS, WithdrawMode
from botwithus.core.walk import moves_mask

TITLE = "Panda-Gem Mining-v2Python"
METHODS = ("Return by Al Kharid lodestone", "Return by Archaeology journal",
           "Powermining", "Return by mystical sand seed")
JOURNAL, SEED = 49429, 54004
BAGS = (31455, 18338)
TOOLS = {1: JOURNAL, 3: SEED}
LABELS = {JOURNAL: "Archaeology journal", SEED: "Mystical sand seed",
          18338: "Gem bag", 31455: "Upgraded gem bag"}
# Uncut ID, cut ID, required Crafting level, output name
GEMS = ((1623, 1607, 20, "sapphire"), (1621, 1605, 27, "emerald"), (1619, 1603, 34, "ruby"))
UNCUT = tuple(row[0] for row in GEMS)
LOOSE = UNCUT + tuple(row[1] for row in GEMS)
BANK_GEMS = UNCUT + (1617, 1631, 6571)
MINE = Tile(3302, 3314, 0)
CHEST = Tile(2887, 3535, 0)
KHARID = Tile(3297, 3184, 0)
GUILD = Tile(3340, 3375, 0)
GARDEN = Tile(3320, 3307, 0)
ON_FOOT = moves_mask(*range(4, 13))
HZ_MAX_STEP_S = 5.0


def near(a, b, distance):
    return a.plane == b.plane and max(abs(a.x-b.x), abs(a.y-b.y)) <= distance


def quantity(view, ids):
    return sum(view.count(i) for i in ids)


def level(player, skill):
    return next((s.actual_level for s in player.skills if s.type_id == skill), 0)


def colour(hexcode):
    return int.from_bytes(bytes.fromhex(hexcode), "little")


WIDTH, HEIGHT = 460, 466
BG, TEXT, MUTED, CARD, ACTIVE, GREEN, GOLD = map(
    colour, ("101A23", "EFF6FA", "B5C9D4", "1D2D3C", "19494B", "75E3C3", "FFD184"))
TOGGLE_RECT = (18, 409, 442, 450)


def hz_lognormal(median: float, sigma: float, low: float, high: float, rng=random) -> float:
    """Right-skewed like human timings: most values near the median, a few far above it."""
    return min(max(median * math.exp(rng.gauss(0.0, sigma)), low), high)

class Persona:
    """How this session's player behaves. Drawn again for every session."""

    def __init__(self, **values) -> None:
        self.speed = 1.0                # every delay is this much longer (>1) or shorter
        self.sigma = 0.10               # spread of the delays (log scale)
        self.outlier_p = 0.008          # chance that a delay of 0.3 s or more is a long, distracted one
        self.outlier_x = 3.0            # how long such a delay can get, times normal
        self.fatigue_h = 0.02           # slower by this much per hour of the session (up to 22%)
        self.react_s = 0.9              # median time to notice something (full backpack, low health)
        self.react_sigma = 0.5
        self.micro_gap_s = 240.0        # median time between micro-pauses
        self.micro_len_s = 8.0          # median length of one
        self.long_pause_p = 0.08        # chance that a pause is a long one (40-150 s)
        for key, value in values.items():
            setattr(self, key, value)
class Humanizer:
    """The shared noise source. Off (plain uniform wiggle) until the host switches it on."""

    def __init__(self, rng=None) -> None:
        self.rng = rng or random
        self.enabled = False
        self.safe = False
        self.persona = Persona()
        self.session_s = 0.0
        self.micro_in: float | None = None
        self.micro_until = 0.0            # monotonic end of the pause in progress
        self.recent: deque = deque(maxlen=60)
        self.stats = {"shaped": 0, "outliers": 0, "lags": 0, "lag_total": 0.0, "pauses": 0, "pause_total": 0.0,
                      "radius": 0, "breaks": 0}
        self.last = {"factor": 1.0, "outlier": None, "lag": None, "pause": None, "break": None}

    @property
    def active(self) -> bool:
        return self.enabled

    def fatigue(self) -> float:
        return 1.0 + min(0.22, self.persona.fatigue_h * self.session_s / 3600.0)

    def factor(self, pct: float = 0.05, value: float | None = None) -> float:
        """One delay multiplier: log-normal noise x persona speed x tiredness, rarely a long one.
        ``value`` is unused (the callers mix seconds and milliseconds): a long delay is at most x3."""
        p = self.persona
        sigma = max(p.sigma, 0.58 * pct)
        f = math.exp(self.rng.gauss(0.0, sigma)) * p.speed * self.fatigue()
        if not self.safe and self.rng.random() < p.outlier_p:
            extra = self.rng.uniform(1.5, p.outlier_x)
            if extra > f:
                f = extra
                self.stats["outliers"] += 1
                self.last["outlier"] = (round(f, 2), time.time())
        f = min(max(f, 0.6), 3.0)
        self.stats["shaped"] += 1
        self.last["factor"] = f
        self.recent.append(f)
        return f

    def _micro_gap(self) -> float:
        return hz_lognormal(self.persona.micro_gap_s, 0.55, 45.0, 1500.0, self.rng)

    def micro_tick(self, playing: bool, dt: float) -> float:
        """Seconds of a micro-pause that is due now, else 0. Counted in play time only."""
        if not self.enabled or self.safe or not playing:
            return 0.0
        if self.micro_in is None:
            self.micro_in = self._micro_gap()
        self.micro_in -= min(max(dt, 0.0), HZ_MAX_STEP_S)
        if self.micro_in > 0:
            return 0.0
        self.micro_in = self._micro_gap()
        p = self.persona
        if self.rng.random() < p.long_pause_p:
            length = self.rng.uniform(40.0, 150.0)
        else:
            length = hz_lognormal(p.micro_len_s, 0.6, 2.0, 35.0, self.rng)
        self.stats["pauses"] += 1
        self.stats["pause_total"] += length
        self.last["pause"] = (round(length, 1), time.time())
        return length


class ControlWindow:
    """A small always-on-top Windows window: Start/Pause and live statistics.

    Runs its own message loop on a separate thread. The button callbacks must only
    set flags. Closing the window counts as Stop.
    """

    _WM_DESTROY, _WM_CLOSE, _WM_SETFONT, _WM_COMMAND = 0x0002, 0x0010, 0x0030, 0x0111
    _WM_QUIT_SCRIPT = 0x8001              # private: close without calling on_stop
    _WM_PAINT, _WM_ERASEBKGND, _WM_LBUTTONUP = 0x000F, 0x0014, 0x0202

    def __init__(self, on_toggle, on_stop, choices, on_select, selected=-1) -> None:
        self.choices = choices
        self.selected = selected
        self.on_select = on_select
        self.on_toggle = on_toggle
        self.on_stop = on_stop
        self.hwnd = None
        self.error: Exception | None = None
        self.data: dict = {}
        self.running = False
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def open(self) -> bool:
        if sys.platform != "win32":
            return False
        self._thread.start()
        self._ready.wait(3)
        return bool(self.hwnd)

    def update(self, data: dict, running: bool) -> None:
        if not self.hwnd or (data == self.data and running == self.running):
            return
        self.data, self.running = data, running
        self._user32.InvalidateRect(self.hwnd, None, False)

    def close(self) -> None:
        if self.hwnd:
            self._user32.PostMessageW(self.hwnd, self._WM_QUIT_SCRIPT, 0, 0)
            self._thread.join(2)

    def _run(self) -> None:
        try:
            self._build_and_pump()
        except Exception as exc:          # reported by the script thread
            self.error = exc
        finally:
            self.hwnd = None
            self._ready.set()

    def _build_and_pump(self) -> None:
        user32 = self._user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
        lresult = wintypes.LPARAM
        wndproc_type = ctypes.WINFUNCTYPE(lresult, wintypes.HWND, wintypes.UINT,
                                          wintypes.WPARAM, wintypes.LPARAM)

        class WNDCLASSW(ctypes.Structure):
            _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", wndproc_type),
                        ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                        ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                        ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                        ("lpszMenuName", wintypes.LPCWSTR),
                        ("lpszClassName", wintypes.LPCWSTR)]

        def declare(func, restype, *argtypes):
            func.restype, func.argtypes = restype, list(argtypes)

        class PAINTSTRUCT(ctypes.Structure):
            _fields_ = [("hdc", wintypes.HDC), ("fErase", wintypes.BOOL),
                        ("rcPaint", wintypes.RECT), ("fRestore", wintypes.BOOL),
                        ("fIncUpdate", wintypes.BOOL),
                        ("rgbReserved", ctypes.c_byte * 32)]

        handle, number, hdc = wintypes.HANDLE, ctypes.c_int, wintypes.HDC
        prect = ctypes.POINTER(wintypes.RECT)
        declare(kernel32.GetModuleHandleW, wintypes.HMODULE, wintypes.LPCWSTR)
        declare(gdi32.GetStockObject, handle, number)
        declare(gdi32.CreateSolidBrush, handle, wintypes.DWORD)
        declare(gdi32.CreateFontW, handle, number, number, number, number, number,
                *([wintypes.DWORD] * 8), wintypes.LPCWSTR)
        declare(gdi32.SelectObject, handle, hdc, handle)
        declare(gdi32.DeleteObject, wintypes.BOOL, handle)
        declare(gdi32.CreateCompatibleDC, hdc, hdc)
        declare(gdi32.CreateCompatibleBitmap, handle, hdc, number, number)
        declare(gdi32.DeleteDC, wintypes.BOOL, hdc)
        declare(gdi32.BitBlt, wintypes.BOOL, hdc, number, number, number, number,
                hdc, number, number, wintypes.DWORD)
        declare(gdi32.RoundRect, wintypes.BOOL, hdc, *([number] * 6))
        declare(gdi32.SetBkMode, number, hdc, number)
        declare(gdi32.SetTextColor, wintypes.DWORD, hdc, wintypes.DWORD)
        declare(user32.FillRect, number, hdc, prect, handle)
        declare(user32.DrawTextW, number, hdc, wintypes.LPCWSTR, number, prect,
                wintypes.UINT)
        declare(user32.BeginPaint, hdc, wintypes.HWND, ctypes.POINTER(PAINTSTRUCT))
        declare(user32.EndPaint, wintypes.BOOL, wintypes.HWND,
                ctypes.POINTER(PAINTSTRUCT))
        declare(user32.InvalidateRect, wintypes.BOOL, wintypes.HWND, prect,
                wintypes.BOOL)
        declare(user32.AdjustWindowRectEx, wintypes.BOOL, prect, wintypes.DWORD,
                wintypes.BOOL, wintypes.DWORD)
        declare(user32.LoadCursorW, wintypes.HANDLE, wintypes.HINSTANCE, ctypes.c_void_p)
        declare(user32.RegisterClassW, wintypes.ATOM, ctypes.POINTER(WNDCLASSW))
        declare(user32.UnregisterClassW, wintypes.BOOL, wintypes.LPCWSTR,
                wintypes.HINSTANCE)
        declare(user32.CreateWindowExW, wintypes.HWND, wintypes.DWORD, wintypes.LPCWSTR,
                wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_int, ctypes.c_int,
                ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HMENU,
                wintypes.HINSTANCE, wintypes.LPVOID)
        declare(user32.DefWindowProcW, lresult, wintypes.HWND, wintypes.UINT,
                wintypes.WPARAM, wintypes.LPARAM)
        declare(user32.SendMessageW, lresult, wintypes.HWND, wintypes.UINT,
                wintypes.WPARAM, wintypes.LPARAM)
        declare(user32.PostMessageW, wintypes.BOOL, wintypes.HWND, wintypes.UINT,
                wintypes.WPARAM, wintypes.LPARAM)
        declare(user32.DestroyWindow, wintypes.BOOL, wintypes.HWND)
        declare(user32.PostQuitMessage, None, ctypes.c_int)
        declare(user32.GetMessageW, wintypes.BOOL, ctypes.POINTER(wintypes.MSG),
                wintypes.HWND, wintypes.UINT, wintypes.UINT)
        declare(user32.TranslateMessage, wintypes.BOOL, ctypes.POINTER(wintypes.MSG))
        declare(user32.DispatchMessageW, lresult, ctypes.POINTER(wintypes.MSG))

        fonts: dict[str, int] = {}

        def font_of(key):
            height, weight = {"small": (-12, 400), "label": (-11, 700),
                              "body": (-14, 400), "bold": (-14, 700),
                              "big": (-23, 700)}[key]
            if key not in fonts:       # 5 = ClearType
                fonts[key] = gdi32.CreateFontW(height, 0, 0, 0, weight, 0, 0, 0,
                                               1, 0, 0, 5, 0, "Segoe UI")
            return fonts[key]

        def box(dc, rect, colour, radius=10):
            brush = gdi32.CreateSolidBrush(colour)
            old_brush = gdi32.SelectObject(dc, brush)
            old_pen = gdi32.SelectObject(dc, gdi32.GetStockObject(8))    # no outline
            gdi32.RoundRect(dc, rect[0], rect[1], rect[2] + 1, rect[3] + 1,
                            radius, radius)
            gdi32.SelectObject(dc, old_brush)
            gdi32.SelectObject(dc, old_pen)
            gdi32.DeleteObject(brush)

        def text(dc, value, rect, font="body", colour=TEXT, align=0):
            old = gdi32.SelectObject(dc, font_of(font))
            gdi32.SetTextColor(dc, colour)
            # single line, vertically centred, no "&" handling, "..." when too long
            user32.DrawTextW(dc, value, -1, ctypes.byref(wintypes.RECT(*rect)),
                             align | 0x4 | 0x20 | 0x800 | 0x8000)
            gdi32.SelectObject(dc, old)
        def render(dc):
            data = self.data
            background = gdi32.CreateSolidBrush(BG)
            user32.FillRect(dc, ctypes.byref(wintypes.RECT(0, 0, WIDTH, HEIGHT)), background)
            gdi32.DeleteObject(background)
            gdi32.SetBkMode(dc, 1)
            text(dc, TITLE, (18, 9, 442, 45), "big")
            text(dc, "AL KHARID  ·  UNCOMMON GEM ROCKS", (20, 42, 440, 63), "label", GREEN)
            for i, method in enumerate(METHODS):
                top = 72 + 40*i
                selected = i == self.selected
                box(dc, (18, top, 442, top+35), ACTIVE if selected else CARD)
                text(dc, "●" if selected else "○", (31, top, 52, top+35), "bold", GREEN)
                text(dc, method, (58, top, 424, top+35), "bold" if selected else "body")
            text(dc, "Action bar  ·  Add the gem bag, mystical sand seed and",
                 (20, 239, 442, 260), "body", MUTED)
            text(dc, "Archaeology journal if you want to use them.",
                 (20, 259, 442, 280), "body", MUTED)
            power = self.selected == 2
            note = ("Bag first. Overflow is cut and dropped, or dropped uncut." if power
                    else "Banks uncut gems. Bring a pickaxe or use the tool belt.")
            text(dc, note, (20, 284, 444, 308), "body", GOLD if power else MUTED)
            box(dc, (18, 316, 442, 397), CARD)
            text(dc, data.get("status", "Select a method and press Start"),
                 (29, 320, 433, 346), "bold", GREEN if self.running else GOLD)
            text(dc, data.get("detail", "Start near a bank with free backpack space."),
                 (29, 345, 433, 368), "body", TEXT)
            text(dc, data.get("stats", ""), (29, 369, 433, 393), "body", MUTED)
            box(dc, TOGGLE_RECT, GOLD if self.running else GREEN)
            text(dc, "Pause" if self.running else data.get("button", "Start"),
                 TOGGLE_RECT, "bold", BG, 1)

        def paint(hwnd):
            """Draw off screen first, then copy in one go (no flicker)."""
            info = PAINTSTRUCT()
            screen = user32.BeginPaint(hwnd, ctypes.byref(info))
            memory = gdi32.CreateCompatibleDC(screen)
            bitmap = gdi32.CreateCompatibleBitmap(screen, WIDTH, HEIGHT)
            old = gdi32.SelectObject(memory, bitmap)
            try:
                render(memory)
                gdi32.BitBlt(screen, 0, 0, WIDTH, HEIGHT, memory, 0, 0, 0x00CC0020)
            except Exception as exc:          # logged by the script thread
                self.error = exc
            finally:
                gdi32.SelectObject(memory, old)
                gdi32.DeleteObject(bitmap)
                gdi32.DeleteDC(memory)
                user32.EndPaint(hwnd, ctypes.byref(info))

        def inside(rect, x, y):
            return rect[0] <= x <= rect[2] and rect[1] <= y <= rect[3]

        def wndproc(hwnd, message, wparam, lparam):
            if message == self._WM_PAINT:
                paint(hwnd)
                return 0
            if message == self._WM_ERASEBKGND:
                return 1
            if message == self._WM_LBUTTONUP:
                x, y = lparam & 0xFFFF, (lparam >> 16) & 0xFFFF
                if inside(TOGGLE_RECT, x, y):
                    self.on_toggle()
                else:
                    for i in range(len(self.choices)):
                        if inside((18,72+40*i,442,107+40*i),x,y):
                            self.on_select(i)
                            break
                user32.InvalidateRect(hwnd,None,False)
                return 0
            elif message == self._WM_CLOSE:
                self.on_stop()
                user32.DestroyWindow(hwnd)
                return 0
            elif message == self._WM_QUIT_SCRIPT:
                user32.DestroyWindow(hwnd)
                return 0
            elif message == self._WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0
            return user32.DefWindowProcW(hwnd, message, wparam, lparam)

        instance = kernel32.GetModuleHandleW(None)
        name = "GemMinerUI%d" % id(self)
        wc = WNDCLASSW()
        wc.lpfnWndProc = self._proc = wndproc_type(wndproc)
        wc.hInstance = instance
        wc.hCursor = user32.LoadCursorW(None, 32512)       # arrow
        wc.lpszClassName = name
        if not user32.RegisterClassW(ctypes.byref(wc)):
            raise ctypes.WinError(ctypes.get_last_error())

        # title bar with close and minimise, visible, children not painted over
        style = 0x10CA0000 | 0x02000000
        outer = wintypes.RECT(0, 0, WIDTH, HEIGHT)
        user32.AdjustWindowRectEx(ctypes.byref(outer), style, False, 0x8)
        window = user32.CreateWindowExW(0x8, name, TITLE, style, 60, 60,
                                        outer.right - outer.left,
                                        outer.bottom - outer.top,
                                        None, None, instance, None)        # 0x8 = topmost
        if not window:
            raise ctypes.WinError(ctypes.get_last_error())
        self.hwnd = window
        self._ready.set()

        message = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(message))
            user32.DispatchMessageW(ctypes.byref(message))
        user32.UnregisterClassW(name, instance)
        for created in fonts.values():
            gdi32.DeleteObject(created)


class Hold(Exception):
    """Wait for the player to correct a specific condition."""


@script_manifest(name="Panda-Gem Mining-v2Python", version="1.1",
                 description="Mine uncommon gem rocks in Al Kharid.", category="Mining")
class GemMiner(BotScript):
    def on_start(self, ctx):
        self.ctx, self.game = ctx, ctx.game
        self.defs = EntityDefs()
        self.running = self.closed = self.walking = False
        self.method = self.session = self.current_session = 0
        self.cancel_requested = False
        self.timer = Humanizer(random.Random())
        self.timer.enabled = True
        self.last = time.monotonic()
        self.rest = self.next_action = self.elapsed = 0
        self.mined = self.xp = 0
        self.previous = self.last_xp = None
        self.errors = 0
        self.started = False
        self.reset()
        self.window = ControlWindow(self.toggle, self.stop, METHODS, self.select, 0)
        if not self.window.open():
            ctx.log.warn("Could not open Panda-Gem Mining-v2Python: %s", self.window.error)
            self.closed = True
        self.refresh()

    def reset(self):
        self.phase = "prepare"
        self.pending = self.wait_key = None
        self.bag = None
        self.bagged = self.walk_tries = self.clicks = 0
        self.full_bag = self.overflow = False
        self.mine_at = self.last_gain = self.idle_at = 0
        self.status = "Ready"
        self.detail = "Start near a bank with free backpack space."
        self.route_goal = None
        self.power_counts = (0, 0, 0)
        self.check_power = False

    def toggle(self):
        if not self.closed:
            self.running = not self.running
            if not self.running:
                self.cancel_requested = True
                self.check_power = True

    def select(self, index):
        if not self.running and index != self.method:
            self.method = index
            self.session += 1
            self.window.selected = index
            self.cancel_requested = True

    def stop(self):
        self.running, self.closed = False, True

    def on_stop(self):
        self.stop()
        try:
            self.cancel()
        finally:
            self.window.close()

    def refresh(self):
        rate = round(3600*self.xp/self.elapsed) if self.elapsed >= 30 else None
        message = self.status
        if not self.running and message not in ("Check setup", "Ready"):
            message = "Paused"
        self.window.update(dict(
            status=message, detail=self.detail,
            stats=f"{self.mined:,} gems    ·    {self.xp:,} XP    ·    " +
                  (f"{rate:,} XP/h" if rate is not None else "XP/h after 30s"),
            button="Resume" if self.started else "Start"), self.running)

    def cancel(self):
        if self.walking:
            self.ctx.navigation.cancel()
            self.walking = False

    def hold(self, message):
        self.running = False
        self.check_power = True
        self.status, self.detail = "Check setup", message
        self.ctx.log.warn("Panda-Gem Mining-v2Python paused: %s", message)
        self.wait_key = None
        self.pending = None
        self.cancel()

    def wait(self, reason, seconds=15):
        if self.wait_key != reason:
            self.wait_key, self.deadline = reason, self.now + seconds
        if self.now >= self.deadline:
            raise Hold(reason)
        self.detail = reason

    def allowed(self):
        return (self.running and not self.closed and not self.ctx.stopping
                and self.session == self.current_session and not self.cancel_requested
                and time.monotonic() >= max(self.next_action, self.rest))

    def action(self, label, fn, receipt=None, timeout=12, delay=1.2, animated=False):
        snap = self.ctx.snapshot()
        me = snap.self_player
        if (not self.allowed() or snap.game_state != 30 or not me.has_tile or me.moving
                or me.tile != self.me.tile or (not animated and me.animation_id != -1)
                or snap.is_interface_open(956) or self.game.target_mode().active):
            return False
        if not self.allowed():
            return False
        now = time.monotonic()
        self.next_action = now + max(delay, 1.4*self.timer.factor())
        self.detail, self.wait_key = label, None
        if receipt:
            self.pending = receipt, now+timeout, label
        if fn() is False:
            raise Hold(label + " refused. Check and resume.")
        self.ctx.log.info("Panda-Gem Mining-v2Python: %s", label)
        return True

    def on_loop(self):
        if self.closed or self.ctx.stopping or not self.window.hwnd:
            return -1
        self.now = time.monotonic()
        dt, self.last = max(0, self.now-self.last), self.now
        try:
            if self.window.error:
                self.ctx.log.warn("Panda-Gem Mining-v2Python window: %s", self.window.error)
                return -1
            if self.cancel_requested:
                self.cancel()
                self.cancel_requested = False
            if self.current_session != self.session:
                self.reset()
                self.current_session = self.session
                self.started = False
                self.previous = None
            if not self.running:
                self.last = self.now
                return 250
            self.started = True
            if self.now < self.rest:
                self.status, self.detail = "Resting", f"Resuming in {math.ceil(self.rest-self.now)}s"
                return 450
            self.snap = self.ctx.snapshot()
            self.me = self.snap.self_player
            if self.snap.game_state != 30 or not self.me.has_tile:
                self.cancel()
                self.check_power = True
                self.status = "Waiting for login"
                return 900
            self.pack = self.game.backpack().view()
            if not self.pack.present:
                self.wait("Waiting for backpack")
                return 650
            self.bank = self.game.bank()
            if self.method == 2:
                counts = tuple(self.pack.count(a)+self.pack.count(b) for a,b,_,_ in GEMS)
                if self.phase != "prepare" and (self.check_power or self.phase != "mine"
                        or not near(self.me.tile, MINE, 12) or self.bank.is_open()):
                    if any(n > old for n,old in zip(counts, self.power_counts)):
                        raise Hold("Extra gems detected. Remove them and resume.")
                self.power_counts = counts
                self.check_power = False
            self.elapsed += min(dt, 5)
            self.timer.session_s = self.elapsed
            self.observe()
            if self.now < self.next_action:
                return 230
            if self.walking:
                self.poll_walk()
            elif self.pending:
                self.receipt()
            elif self.me.moving:
                self.detail = "Waiting for movement to finish"
            elif self.snap.is_interface_open(956) or self.game.target_mode().active:
                self.wait("Close the shop or clear the selected item.")
            elif any(self.snap.is_interface_open(i) for i in (1184,1186,1189,1191)):
                self.wait("Finish the dialogue and resume.")
            else:
                pause = self.timer.micro_tick(True, dt)
                if pause:
                    self.rest = self.now + pause
                else:
                    self.step()
            self.errors = 0
        except StopRequested:
            raise
        except Hold as exc:
            self.hold(str(exc))
        except Exception as exc:
            self.errors += 1
            self.ctx.log.warn("Panda-Gem Mining-v2Python read: %s", exc)
            self.detail = "Waiting for the client"
            if self.errors >= 4:
                self.hold("Client unavailable. Check login and resume.")
            return 1600
        finally:
            self.refresh()
        return 420

    def observe(self):
        count = quantity(self.pack, UNCUT)
        if self.previous is not None and self.phase == "mine" and count > self.previous:
            self.mined += count-self.previous
        self.previous = count
        stat = next((s for s in self.me.skills if s.type_id == Skill.MINING), None)
        if stat and stat.experience > 0:
            if self.last_xp is not None and stat.experience > self.last_xp:
                self.xp += stat.experience-self.last_xp
                self.last_gain, self.clicks = self.now, 0
            self.last_xp = max(self.last_xp or 0, stat.experience)

    def receipt(self):
        event, until, label = self.pending
        kind, *args = event
        self.detail = label + " …"
        ok = False
        if kind == "open":
            ok = self.bank.is_open()
        elif kind == "close":
            ok = not self.bank.is_open()
            if ok:
                self.phase = "return"
        elif kind == "map":
            ok = self.game.lodestones().is_open()
        elif kind == "travel":
            tile, radius, phase = args
            ok = (near(self.me.tile, tile, radius) and not self.me.moving
                  and self.me.animation_id == -1 and not self.game.lodestones().is_open())
            if ok:
                self.phase = phase
                self.walk_tries = 0
        elif kind == "withdraw":
            ok = self.pack.count(args[0]) == args[1]+1
        elif kind == "deposit":
            ident, before, amount = args
            stock = self.bank.view()
            ok = stock.present and self.pack.count(ident) == 0 and stock.count(ident) >= before+amount
        elif kind == "empty":
            stock = self.bank.view()
            ok = stock.present and quantity(stock, BANK_GEMS) >= args[0]+max(1,self.bagged)
            if ok:
                self.bagged, self.full_bag = 0, False
        elif kind == "fill":
            moved = args[0]-quantity(self.pack, UNCUT)
            if moved > 0:
                self.bagged += moved
                self.full_bag = moved < args[0]
                ok = True
            elif self.now >= until:
                # The bag may already be full. Never empty it onto the ground.
                self.full_bag, ok = True, True
        elif kind == "drop":
            ok = self.pack.count(args[0]) == args[1]-1
        elif kind == "craft":
            ok = self.snap.is_interface_open(1370) or self.pack.count(args[0]) < args[1]
        elif kind == "cut":
            ok = (self.pack.count(args[0]) < args[1] and not self.snap.is_interface_open(1370)
                  and self.me.animation_id == -1)
        if ok:
            self.pending = None
            self.wait_key = None
            self.next_action = self.now + 0.6
        elif self.now >= until:
            if kind == "travel":
                self.phase = "prepare" if args[-1] == "bank" else "return"
            raise Hold(label + " unconfirmed. Check and resume.")

    def walk(self, goal):
        nav = self.ctx.navigation
        if nav is None or not nav.has_progress:
            raise Hold("Enable navigation or walk there manually.")
        if goal != self.route_goal:
            self.route_goal, self.walk_tries = goal, 0
        if self.walk_tries >= 3:
            self.walk_tries = 0
            raise Hold("Route blocked. Move closer and resume.")
        if self.action("Walking to " + ("bank" if goal == CHEST else "gem rocks"),
                       lambda: nav.start(goal, radius=3, disabled_moves=ON_FOOT)):
            self.walking = True
            self.walk_until = self.now+150
            self.walk_tries += 1

    def poll_walk(self):
        if self.now >= self.walk_until or near(self.me.tile,self.route_goal,3):
            self.cancel()
        else:
            result = self.ctx.navigation.wait(300)
            if result is not None and result.is_running:
                return
            self.walking = False
        self.next_action = self.now+1.6

    def lodestone(self, stone, tile, destination):
        network = self.game.lodestones()
        if not network.is_unlocked(stone):
            raise Hold("Unlock " + stone.name.replace("_"," ").title() + " lodestone.")
        if not network.is_open():
            self.action("Opening lodestone map", network.open, ("map",))
        else:
            self.action("Teleporting to "+stone.name.replace("_"," ").title(),
                        lambda: self.game.queue_action(component_click(*stone.button_ref.component(), option=1)),
                        ("travel", tile, 42, destination), 32)

    def bar_item(self, ident):
        bars = self.game.action_bar()
        for index in range(1,19):
            for slot in bars.slots_of(index):
                if getattr(slot,"item_id",None) == ident:
                    return True
        raise Hold("Add " + LABELS[ident] + " to an action bar.")

    def use(self, ident, operation, label, event, timeout=12):
        self.bar_item(ident)
        slot = self.game.backpack().view().first(ident)
        if not slot:
            raise Hold("Check " + LABELS[ident] + " in your backpack.")
        def press():
            # Prefer the exact active-bar operation; a secondary bar can use the same item by slot.
            for held in self.game.action_bar().slots():
                if getattr(held,"item_id",None) != ident:
                    continue
                comp = 66 + 13*(held.slot-1)
                ops = self.game.component_ops(1430,comp).ops
                matches = [o.op for o in ops if o.name.strip().casefold()==operation.casefold()]
                if len(matches)==1 and self.allowed_live():
                    self.game.queue_action(component_click(1430,comp,option=matches[0],sub_slot=-1))
                    return True
            current = self.game.backpack().view().slot(slot.slot)
            return bool(current and current.item_id == ident and self.allowed_live()
                        and self.game.backpack().interact(slot.slot,operation))
        self.action(label, press, event, timeout)

    def allowed_live(self):
        me = self.ctx.snapshot().self_player
        return (self.running and not self.closed and not self.ctx.stopping and not self.cancel_requested
                and self.current_session == self.session and me.has_tile and not me.moving
                and me.tile == self.me.tile and not self.bank.is_open())

    def step(self):
        if level(self.me,Skill.MINING) < 20:
            raise Hold("Uncommon gem rocks require Mining 20.")
        if self.bank.is_open():
            if self.phase not in ("prepare","bank"):
                self.wait("Close the bank to continue.")
                return
            self.banking()
            return
        if self.snap.is_interface_open(1370):
            if self.method == 2 and self.overflow and self.phase == "mine":
                self.power()
            else:
                self.wait("Close the open crafting window.")
            return
        if self.phase in ("prepare","bank"):
            self.status = "Checking bank" if self.phase == "prepare" else "Banking gems"
            if self.me.animation_id != -1:
                return self.wait("Waiting for mining to stop.",30)
            if near(self.me.tile,CHEST,6):
                self.action("Opening bank",self.bank.open,("open",),16)
            elif near(self.me.tile,CHEST,45):
                self.walk(CHEST)
            elif self.phase == "prepare" and self.near_bank():
                self.action("Opening nearby bank",self.bank.open,("open",),16)
            else:
                self.lodestone(Lodestone.BURTHORPE,CHEST,"bank")
            return
        if self.phase == "return":
            self.status = "Returning to the rocks"
            if near(self.me.tile,MINE,20):
                self.phase = "mine"
            elif self.method == 1:
                if near(self.me.tile,GUILD,25):
                    self.phase = "mine"
                else:
                    self.use(JOURNAL,"Teleport","Using Archaeology journal",("travel",GUILD,40,"mine"),25)
            elif self.method == 3:
                self.use(SEED,"Plant","Using mystical sand seed",("travel",GARDEN,34,"mine"),25)
            elif near(self.me.tile,KHARID,35):
                self.phase = "mine"
            else:
                self.lodestone(Lodestone.AL_KHARID,KHARID,"mine")
            return
        if self.overflow:
            self.power()
        elif self.pack.is_full():
            self.status = "Backpack full"
            loose = quantity(self.pack,UNCUT)
            if self.bag and not self.full_bag and loose:
                self.use(self.bag,"Fill","Filling gem bag",("fill",loose),6)
            elif self.method == 2:
                if not quantity(self.pack,LOOSE):
                    raise Hold("No gems to drop. Free backpack space.")
                self.overflow = True
            else:
                self.phase = "bank"
        else:
            self.mine()

    def near_bank(self):
        return any(not o.hidden and not getattr(o,"deleted",False)
                   and (self.defs.name(o) or "").casefold() in ("bank chest","bank booth","bank counter")
                   and self.defs.has_option(o,"Bank")
                   for o in SceneObjects(self.snap).on_plane(self.me.tile.plane).within(self.me.tile,6).all())

    def banking(self):
        self.status = "Preparing at the bank"
        stock = self.bank.view()
        if not stock.present:
            return self.wait("Reading the bank.")
        if self.method == 2 and quantity(self.pack,LOOSE):
            raise Hold("Bank loose gems before starting power mode.")
        for item in self.pack.occupied():
            ident = item.item_id
            if ident in UNCUT or "geode" in (item_name(ident) or "").casefold():
                self.action("Depositing "+(item_name(ident) or "gems"),lambda:self.bank.deposit(ident),
                            ("deposit",ident,stock.count(ident),self.pack.count(ident)))
                return
        self.bag = next((i for i in BAGS if self.pack.count(i)),None)
        if self.bagged or self.full_bag:
            if not self.bag:
                raise Hold("Gem bag missing. Check the backpack.")
            iface, comp = COMPONENT_REFS[BACKPACK_COMPONENT].component()
            slot = self.pack.first(self.bag).slot
            options = [o.op for o in self.game.component_ops(iface,comp,slot).ops
                       if "empty" in o.name.casefold()]
            if len(options)!=1:
                return self.wait("Check the bag's Empty option in the bank.")
            before = quantity(stock,BANK_GEMS)
            def empty():
                current = self.game.backpack().view().slot(slot)
                if not current or current.item_id != self.bag or not self.bank.is_open():
                    return False
                self.game.queue_action(component_click(iface,comp,option=options[0],sub_slot=slot))
            self.action("Emptying bag into bank",empty,("empty",before))
            return
        required = TOOLS.get(self.method)
        if required and not self.pack.count(required) and not stock.count(required):
            raise Hold("Missing "+LABELS[required]+" in bank.")
        wanted = [] if self.bag else [i for i in BAGS if stock.count(i)][:1]
        if required and not self.pack.count(required):
            wanted.append(required)
        if wanted:
            ident = wanted[0]
            if self.bank.withdraw_mode()!=WithdrawMode.ITEM:
                raise Hold("Set bank withdrawals to Item mode.")
            if self.pack.free_slots()<2:
                raise Hold("Free space for supplies and mining.")
            self.action("Taking "+LABELS[ident],lambda:self.bank.withdraw(ident),
                        ("withdraw",ident,self.pack.count(ident)))
            return
        if self.pack.is_full():
            raise Hold("Free at least one backpack slot.")
        for ident in (self.bag, required):
            if ident:
                self.bar_item(ident)
        self.action("Closing bank", self.bank.close, ("close",))

    def mine(self):
        self.status = "Al Kharid gem rocks"
        me = self.me
        if not near(me.tile,MINE,10) or me.tile.x < 3295:
            self.detail = "Walking to the rocks"
            if me.animation_id == -1:
                self.walk(MINE)
            return
        self.walk_tries = 0
        self.detail = "Mining with gem bag" if self.bag and not self.full_bag else "Mining into backpack"
        active = me.animation_id != -1
        if active:
            self.idle_at = 0
            if self.now - self.mine_at < 6:
                return
            if self.now-max(self.last_gain,self.mine_at) > 50 and self.mine_at:
                return self.wait("No Mining XP. Check the rock or pickaxe.")
            reply = self.game.headbars("player",me.server_index)
            stamina = next((b.value for b in reply.headbars if b.headbar_id==5),None) if reply.ok else None
            if stamina is None or stamina > 64 or not self.mine_at:
                return
        else:
            self.idle_at = self.idle_at or self.now
            if self.now-self.idle_at < 3 or self.now-self.mine_at < 5:
                return
        if self.clicks >= 5:
            self.clicks = 0
            raise Hold("No Mining XP. Check level and pickaxe.")
        candidates = []
        for obj in SceneObjects(self.snap).on_plane(0).within(me.tile,12).all():
            if (obj.hidden or getattr(obj,"deleted",False) or not near(obj.tile,MINE,12)
                    or (self.defs.name(obj) or "").casefold()!="uncommon gem rock"):
                continue
            slot = self.defs.option_slot(obj,"Mine")
            if slot is not None:
                candidates.append((obj,slot))
        if not candidates:
            return self.wait("Move closer to the uncommon gem rocks.")
        candidates.sort(key=lambda pair:max(abs(me.tile.x-pair[0].tile.x),abs(me.tile.y-pair[0].tile.y)))
        obj, slot = candidates[self.clicks % min(2,len(candidates))]
        if self.action("Mining gem rock",lambda:self.game.queue_action(object_action(obj,slot)),
                       delay=2.2,animated=active):
            self.mine_at = self.now
            self.clicks += 1
            self.idle_at = 0

    def power(self):
        if not near(self.me.tile, MINE, 12):
            raise Hold("Return to the gem rocks before dropping.")
        self.status = "Powermining · overflow"
        if self.me.animation_id != -1:
            return
        craft = level(self.me,Skill.CRAFTING)
        if not craft:
            return self.wait("Reading your Crafting level.")
        opened = self.snap.is_interface_open(1370)
        for raw, cut, minimum, name in GEMS:
            count = self.pack.count(raw)
            if count and craft >= minimum:
                if not opened:
                    self.item_action(raw,"Craft",("craft",raw,count))
                    return
                ident = self.game.varp(1170)
                data = self.game.component(1370,13) or {}
                title = re.sub("<[^>]+>","",str(data.get("text") or "")).strip().casefold()
                if (ident != cut or (title and title != name and not title.startswith(name+" x"))):
                    return self.wait("Check the selected "+name+" recipe.")
                for node in self.game.components(1370,30).visible().all():
                    if node.sub not in (-1,3):
                        continue
                    options = node.options()
                    op = next((s for s in options if s.casefold() in
                               ("cut","cut all","make","make all","craft")),None)
                    if op:
                        self.action("Cutting "+name,lambda:node.interact(op),("cut",raw,count),85)
                        return
                    if node.sub == 3 and not options:
                        self.action("Cutting "+name,lambda:self.game.queue_action(
                            component_click(1370,30,option=1,sub_slot=3)),("cut",raw,count),85)
                        return
                return self.wait("Check the Cut button.")
        if opened:
            return self.wait("Close the gem cutting window.")
        for ident in LOOSE:
            if self.pack.count(ident):
                self.item_action(ident,"Drop",("drop",ident,self.pack.count(ident)))
                return
        self.overflow = False

    def item_action(self, ident, operation, event):
        item = self.pack.first(ident)
        def click():
            backpack = self.game.backpack()
            current = backpack.view().slot(item.slot)
            return bool(current and current.item_id == ident and self.allowed_live()
                        and backpack.interact(item.slot,operation))
        self.action(operation+" "+(item_name(ident) or "gem"),click,event)
