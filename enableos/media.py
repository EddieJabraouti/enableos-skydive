"""What is playing on this PC, from Windows' own media controls: any player, any browser tab, no pictures needed."""
from __future__ import annotations

import asyncio
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone

from .catalog import squash

PLAYING = 4
_worker = ThreadPoolExecutor(1, thread_name_prefix="media")     # its own thread, so a hung player cannot block the hands


@dataclass
class Media:
    title: str
    artist: str
    playing: bool
    at: float           # seconds
    length: float
    in_front: bool      # the window in front is the one playing it
    session: object = None

    def __str__(self) -> str:
        clock = lambda s: f"{int(s) // 60}:{int(s) % 60:02d}"
        return (f"“{self.title[:100]}”" + (f" by {self.artist[:60]}" if self.artist else "")
                + f", {'playing' if self.playing else 'paused'}" + (f" at {clock(self.at)} of {clock(self.length)}" if self.length else "")
                + (", in the window in front" if self.in_front else ", not in the window in front"))


def pick(found: list[Media]) -> Media | None:
    """What "the video" means: the one being looked at, or else the one that can be heard."""
    return next((m for m in found if m.in_front), None) or next((m for m in found if m.playing), None)


def shows(window: str, title: str) -> bool:
    return len(squash(title)) >= 2 and squash(title) in squash(window)


async def _all(window: str) -> list[Media]:
    from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Manager
    out = []
    for s in (await Manager.request_async()).get_sessions():
        try:
            p, t = await s.try_get_media_properties_async(), s.get_timeline_properties()
            title = p.title or ""
            playing, length = s.get_playback_info().playback_status == PLAYING, t.end_time.total_seconds()
            at = t.position.total_seconds()
            if playing and length:      # players report where they were at some moment, not where they are
                at = min(length, at + max(0, (datetime.now(timezone.utc) - t.last_updated_time).total_seconds()))
            out.append(Media(title, p.artist or "", playing, at, length, shows(window, title), s))
        except OSError:         # it closed while being asked
            continue
    return out


def _wait(coroutine, seconds: float = 2):
    return _worker.submit(lambda: asyncio.run(asyncio.wait_for(coroutine, seconds))).result(seconds + 1)


def current(window: str) -> Media | None:
    """`window` is the title of the window in front."""
    try:
        return pick(_wait(_all(window), 1))
    except Exception:
        return None


def play(window: str, on: bool) -> str:
    """Play or pause, never the opposite by accident."""
    async def go():
        found = await _all(window)
        m = pick(found) or (found[0] if found else None)
        if not m:
            raise RuntimeError("nothing is loaded that could play" if on else "nothing is playing")
        if m.playing == on:
            raise RuntimeError(f"{m.title[:60] or 'it'} is already {'playing' if on else 'paused'}; they may mean something on the screen")
        if not await (m.session.try_play_async() if on else m.session.try_pause_async()):
            raise RuntimeError("the player refused; use its own controls")
        return f"{'playing' if on else 'paused'} {m.title[:60]}".strip()
    return _wait(go())


def seek(window: str, to: float | None = None, by: float = 0) -> str:
    """Moves to a second, or by some seconds, and plays on."""
    async def go():
        m = pick(await _all(window))
        if not m:
            raise RuntimeError("nothing is playing that Windows can control")
        if not m.session.get_playback_info().controls.is_playback_position_enabled:
            raise RuntimeError("this player does not let Windows move its position; use its own controls")
        at = to if to is not None else max(0, min(m.length or 1e9, m.at + by))
        if not await m.session.try_change_playback_position_async(int(at * 1e7)):
            raise RuntimeError("the player refused to move; use its own controls")
        if not m.playing:
            await m.session.try_play_async()
        return m.title
    title = _wait(go())
    return (f"playing {title[:60]} from the start" if to == 0 else f"moved in {title[:60]}").strip()


_WHAT = r"(?:video|song|track|movie|film|episode|music|clip|podcast|show|playlist)"
RESTART = re.compile(
    rf"(?:play|start|restart|watch|rewind|replay|put)(?: (?:the|this|that|my))?(?: (?:it|this|that|(?:you ?tube )?{_WHAT}))?"
    r"(?: (?:on you ?tube|i'm watching))?(?: back)?(?: (?:over )?(?:again )?(?:from|to) the (?:very )?(?:beginning|start|top))"
    rf"|(?:restart|replay|rewind) (?:the|this|that|my) (?:you ?tube )?{_WHAT}(?: over| again| over again)?"
    rf"|go back to the (?:very )?(?:beginning|start)(?: of (?:the|this|that) {_WHAT})?")
# Playing one of these is watching or listening, not a game to be played.
WATCHING = re.compile(rf"\b{_WHAT}s?\b|\bfrom the (?:very )?(?:beginning|start|top)\b|\b(?:you ?tube|netflix|spotify)\b")
