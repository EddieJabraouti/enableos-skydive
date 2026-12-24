"""Thin Win32 layer: input injection, windows, theme and volume."""
from __future__ import annotations

import contextlib
import ctypes
import os
import re
import threading
import time
import winreg
from ctypes import wintypes as w

from .catalog import squash

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
advapi32.OpenProcessToken.argtypes = [w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE)]
advapi32.GetTokenInformation.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD, ctypes.c_void_p]
user32.WindowFromPoint.argtypes = [w.POINT]
user32.WindowFromPoint.restype = w.HWND
user32.GetForegroundWindow.restype = w.HWND
user32.GetShellWindow.restype = w.HWND
user32.GetWindow.restype = w.HWND
user32.GetAncestor.restype = w.HWND
user32.GetAncestor.argtypes = [w.HWND, w.UINT]
user32.MonitorFromWindow.restype = w.HANDLE
user32.MonitorFromWindow.argtypes = [w.HWND, w.DWORD]
user32.SendMessageTimeoutW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPCWSTR, w.UINT, w.UINT, ctypes.c_void_p]
user32.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
kernel32.OpenProcess.restype = w.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]
kernel32.CloseHandle.argtypes = [w.HANDLE]
for _f in ("IsWindowVisible", "IsIconic", "SetForegroundWindow", "GetWindowTextLengthW"):
    getattr(user32, _f).argtypes = [w.HWND]
user32.ShowWindow.argtypes = [w.HWND, ctypes.c_int]
user32.GetWindowTextW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
user32.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.POINTER(w.DWORD)]


class Interrupted(Exception):
    """The user took over: pressed Esc twice, pressed Stop, or said stop."""


# ---- input ---------------------------------------------------------------
class _KI(ctypes.Structure):
    _fields_ = [("vk", w.WORD), ("scan", w.WORD), ("flags", w.DWORD), ("time", w.DWORD), ("extra", ctypes.c_size_t)]


class _MI(ctypes.Structure):
    _fields_ = [("dx", w.LONG), ("dy", w.LONG), ("data", w.DWORD), ("flags", w.DWORD), ("time", w.DWORD),
                ("extra", ctypes.c_size_t)]


class _U(ctypes.Union):
    _fields_ = [("ki", _KI), ("mi", _MI)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", w.DWORD), ("u", _U)]


KEYUP, UNICODE, EXTENDED = 2, 4, 1
VK = {"ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B, "windows": 0x5B, "enter": 0x0D,
      "return": 0x0D, "tab": 9, "esc": 0x1B, "escape": 0x1B, "space": 0x20, "backspace": 8, "delete": 0x2E,
      "del": 0x2E, "insert": 0x2D, "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22, "left": 0x25,
      "up": 0x26, "right": 0x27, "down": 0x28, "printscreen": 0x2C, "play_pause": 0xB3, "next": 0xB0,
      "previous": 0xB1, **{f"f{i}": 0x6F + i for i in range(1, 25)}}
_EXT = {0x5B, 0x2E, 0x2D, 0x24, 0x23, 0x21, 0x22, 0x25, 0x26, 0x27, 0x28, 0xB3, 0xB0, 0xB1}
last_injected_esc = 0.0
last_injected = 0.0         # tells our own clicks and keys from the user's


def _send(events: list[INPUT]) -> None:
    global last_injected
    last_injected = time.monotonic()
    arr = (INPUT * len(events))(*events)
    if user32.SendInput(len(events), arr, ctypes.sizeof(INPUT)) != len(events):
        raise RuntimeError("Windows blocked the input (the target app may be running as administrator)")


def _key(vk: int, up: bool = False) -> INPUT:
    flags = (KEYUP if up else 0) | (EXTENDED if vk in _EXT else 0)
    return INPUT(1, _U(ki=_KI(vk, user32.MapVirtualKeyW(vk, 0), flags, 0, 0)))


def parse_combo(combo: str) -> list[int]:
    codes = []
    for part in combo.lower().replace(" ", "").split("+"):
        if part in VK:
            codes.append(VK[part])
        elif len(part) == 1 and (scan := user32.VkKeyScanW(ord(part))) != -1:
            codes.append(scan & 0xFF)
        else:
            raise ValueError(f"unknown key '{part}'")
    return codes


def press(combo: str) -> None:
    global last_injected_esc
    codes = parse_combo(combo)
    if 0x1B in codes:
        last_injected_esc = time.monotonic()
    _send([_key(c) for c in codes] + [_key(c, True) for c in reversed(codes)])


def type_text(text: str, stop: threading.Event) -> None:
    # Emoji go alone, with a pause either side: some apps let them overtake text still in the queue.
    for part in re.findall(r"[^\U00010000-\U0010ffff]{1,16}|[\U00010000-\U0010ffff]", text):
        if stop.is_set():
            raise Interrupted
        emoji = ord(part[0]) > 0xFFFF
        if emoji:
            time.sleep(0.03)
        ev = []
        for ch in part:
            if ch == "\n":     # a line break, never a bare Enter: Enter can send or run things
                ev += [_key(0x10), _key(0x0D), _key(0x0D, True), _key(0x10, True)]
                continue
            units = ch.encode("utf-16-le")
            codes = [int.from_bytes(units[j:j + 2], "little") for j in range(0, len(units), 2)]
            ev += [INPUT(1, _U(ki=_KI(0, c, UNICODE | up, 0, 0))) for up in (0, KEYUP) for c in codes]
        _send(ev)
        time.sleep(0.03 if emoji else 0.004)


NOTICE = 0.045           # seconds an app needs to see where the mouse is: three frames


def cursor() -> tuple[int, int]:
    p = w.POINT()
    user32.GetCursorPos(ctypes.byref(p))
    return p.x, p.y


def click(button: str = "left", count: int = 1) -> None:
    down, up = {"left": (2, 4), "right": (8, 16), "middle": (32, 64)}[button]
    _send([INPUT(0, _U(mi=_MI(0, 0, 0, f, 0, 0))) for _ in range(count) for f in (down, up)])


def at(x: int, y: int) -> int:
    """The top-level window under a point."""
    return user32.GetAncestor(user32.WindowFromPoint(w.POINT(x, y)), 2) or 0


def move(x: float, y: float) -> None:
    """Moves the mouse as a hand would. Modern apps follow these events, and do not notice a cursor that is simply put somewhere."""
    left, top, width, height = (user32.GetSystemMetrics(i) for i in (76, 77, 78, 79))       # all monitors together
    _send([INPUT(0, _U(mi=_MI(int((x - left) * 65536 / width) + 1, int((y - top) * 65536 / height) + 1, 0, 0xC001, 0, 0)))])


def _button(name: str, up: bool = False) -> None:
    flag = {"left": 2, "right": 8, "middle": 32}[name] << up
    _send([INPUT(0, _U(mi=_MI(0, 0, 0, flag, 0, 0)))])


@contextlib.contextmanager
def visiting(x: int, y: int):
    """The mouse goes there, gives the app a moment to notice, and is back where the user left it afterwards."""
    home = cursor()
    hit = user32.WindowFromPoint(w.POINT(int(x), int(y)))
    bar = user32.GetAncestor(hit, 2) if hit and is_mine(hit) else 0
    if bar:                 # our bar is over that spot: let this fall through it
        style = user32.GetWindowLongW(w.HWND(bar), -20)
        user32.SetWindowLongW(w.HWND(bar), -20, style | 0x80020)
    move(x, y)
    try:
        time.sleep(NOTICE)
        yield
        time.sleep(NOTICE)      # leaving sooner drags along whatever the app has not finished with
    finally:
        user32.SetCursorPos(*home)
        if bar:
            user32.SetWindowLongW(w.HWND(bar), -20, style)


def tap(x: int, y: int, button: str = "left", count: int = 1, held: float = 0) -> None:
    """A real click, for things automation cannot press. `held` is for games, which sample the mouse once a frame."""
    with visiting(x, y):
        for n in range(count):
            if n:
                time.sleep(0.03)
            _button(button)
            try:
                time.sleep(held or 0.02)
            finally:
                _button(button, up=True)


def hover(x: int, y: int, seconds: float, stop: threading.Event) -> None:
    with visiting(x, y):
        stop.wait(seconds)


def drag(points: list[tuple[int, int]], stop: threading.Event, button: str = "left", held: float = 0) -> None:
    """Presses at the first point, glides through the others and lets go at the last. With one point it is a long press.
    The button is always released, whatever happens."""
    with visiting(*points[0]):
        _button(button)
        try:
            stop.wait(max(NOTICE, held))
            quick = 4 if len(points) > 8 else 12         # a curve has its own points; a straight line needs some in between
            for (x, y), (x2, y2) in zip(points, points[1:]):
                steps = max(2, min(quick, int(max(abs(x2 - x), abs(y2 - y)) / 6)))
                for i in range(1, steps + 1):
                    if stop.wait(0.01):
                        return
                    move(x + (x2 - x) * i / steps, y + (y2 - y) * i / steps)
            stop.wait(NOTICE)
        finally:
            _button(button, up=True)


def hold(combo: str, seconds: float, stop: threading.Event) -> None:
    codes = parse_combo(combo)
    _send([_key(c) for c in codes])
    try:
        stop.wait(seconds)
    finally:
        _send([_key(c, True) for c in reversed(codes)])


def wheel(notches: int) -> None:
    _send([INPUT(0, _U(mi=_MI(0, 0, (notches * 120) & 0xFFFFFFFF, 0x0800, 0, 0)))])


def scroll(notches: int) -> None:
    """The wheel goes to whatever is under the mouse, so visit the active window if it is elsewhere."""
    r, (x, y) = w.RECT(), cursor()
    user32.GetWindowRect(w.HWND(foreground()), ctypes.byref(r))
    if r.left <= x < r.right and r.top <= y < r.bottom:
        return wheel(notches)
    user32.SetCursorPos((r.left + r.right) // 2, (r.top + r.bottom) // 2)
    try:
        wheel(notches)
        time.sleep(0.03)
    finally:
        user32.SetCursorPos(x, y)


# ---- windows -------------------------------------------------------------
def title(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(user32.GetWindowTextLengthW(hwnd) + 1)
    user32.GetWindowTextW(hwnd, buf, len(buf))
    return buf.value


def class_name(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(w.HWND(hwnd), buf, 256)
    return buf.value


def exe(hwnd) -> str:
    pid = w.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    h = kernel32.OpenProcess(0x1000, False, pid.value)
    if not h:
        return ""
    try:
        buf, n = ctypes.create_unicode_buffer(1024), w.DWORD(1024)
        ok = kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n))
        return os.path.basename(buf.value).lower() if ok else ""
    finally:
        kernel32.CloseHandle(h)


def elevated(hwnd) -> bool:
    """True when the window belongs to an administrator app and we are not one: Windows then
    ignores everything we send it."""
    if ctypes.windll.shell32.IsUserAnAdmin():
        return False
    pid = w.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    h = kernel32.OpenProcess(0x1000, False, pid.value)
    if not h:
        return True
    token = w.HANDLE()
    try:
        if not advapi32.OpenProcessToken(h, 0x0008, ctypes.byref(token)):
            return True
        value, size = w.DWORD(), w.DWORD()
        advapi32.GetTokenInformation(token, 20, ctypes.byref(value), 4, ctypes.byref(size))
        return bool(value.value)
    finally:
        if token:
            kernel32.CloseHandle(token)
        kernel32.CloseHandle(h)


def find_window(name: str) -> int:
    """The topmost open window of an app, by program name or the app name at the end of its title."""
    want = squash(name)
    for h in windows():
        t = title(h)
        if want and want in (squash(exe(h).removesuffix(".exe")), squash(t), squash(re.split(r" [-–—|] ", t)[-1])):
            return h
    return 0


def is_mine(hwnd) -> bool:
    pid = w.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value == os.getpid()


def windows() -> list[int]:
    out = []

    @ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    def cb(h, _):
        if user32.IsWindowVisible(h) and user32.GetWindowTextLengthW(h) and not cloaked(h) and not is_mine(h):
            out.append(h)
        return True
    user32.EnumWindows(cb, 0)
    return out


def cloaked(hwnd) -> bool:
    v = w.DWORD()
    ctypes.windll.dwmapi.DwmGetWindowAttribute(w.HWND(hwnd), 14, ctypes.byref(v), 4)
    return bool(v.value)


def foreground() -> int:
    return host(user32.GetForegroundWindow() or 0)


def host(h: int) -> int:
    """The window a floating toolbar or menu belongs to: it has no title bar and leaves its window usable. A dialog, which does not,
    stands for itself. Without this a picture of "the active window" shows only the toolbar."""
    owner = user32.GetWindow(w.HWND(h), 4) if h else 0
    if owner and not user32.GetWindowLongW(w.HWND(h), -16) & 0xC00000 and user32.IsWindowVisible(w.HWND(owner)) and user32.IsWindowEnabled(w.HWND(owner)):
        return owner
    return h


def focus(hwnd) -> bool:
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)
    # Windows only lets the process that last received input change the foreground window.
    _send([_key(0x87), _key(0x87, True)])       # F24: counts as input, does nothing
    user32.SetForegroundWindow(hwnd)
    return foreground() == hwnd


def window_action(action: str, hwnd: int = 0) -> None:
    """Acts on `hwnd`, or on the active window."""
    if action == "show_desktop":
        return press("win+d")
    h = hwnd or foreground()
    if not h or h == user32.GetShellWindow() or is_mine(h):
        raise RuntimeError("no window is active")
    if action.startswith("snap_"):
        if h != foreground() and not focus(h):
            raise RuntimeError("Windows would not bring that window to the front")
        return press("win+" + action[5:])
    if action == "close":
        user32.PostMessageW(h, 0x0010, 0, 0)    # WM_CLOSE: the app can still ask to save
    else:
        user32.ShowWindow(h, {"minimize": 6, "maximize": 3, "restore": 9}[action])


# ---- system --------------------------------------------------------------
def set_theme(mode: str) -> None:
    light = int(mode == "light")
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER,
                          r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
        for name in ("AppsUseLightTheme", "SystemUsesLightTheme"):
            winreg.SetValueEx(k, name, 0, winreg.REG_DWORD, light)
    # Runs apart: a hung app would otherwise hold up the next action.
    threading.Thread(target=lambda: user32.SendMessageTimeoutW(
        w.HWND(0xFFFF), 0x001A, 0, "ImmersiveColorSet", 2, 200, None), daemon=True).start()


def set_volume(level: int | None = None, change: int | None = None, mute: bool | None = None) -> str:
    from pycaw.pycaw import AudioUtilities
    vol = AudioUtilities.GetSpeakers().EndpointVolume
    if mute is not None:
        vol.SetMute(int(mute), None)
        return "muted" if mute else "unmuted"
    now = round(vol.GetMasterVolumeLevelScalar() * 100)
    new = max(0, min(100, level if level is not None else now + (change or 0)))
    vol.SetMasterVolumeLevelScalar(new / 100, None)
    if new:
        vol.SetMute(0, None)
    return f"volume {new}%"
