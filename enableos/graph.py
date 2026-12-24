"""How the user uses this PC, as a graph that grows by itself and stays in memory.db.

    app --> app            what they turn to next, across the whole PC
    app -- place           the pages and folders they keep going back to
    control --> control    what they press next, inside one app or website

A website counts as an app of its own, whichever browser it is in. Counting repeats is all the learning there is, so it
costs nothing and no model is involved. Something done once is noise; something done SURE times is a habit.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

import numpy as np
from rapidfuzz import fuzz

from .reflex import FILLER, TAIL, clean

log = logging.getLogger(__name__)
SCHEMA = """
create table if not exists node(id integer primary key, kind text, app text, name text, target text, seen integer, last real,
                                unique(kind, app, target));
create table if not exists edge(a integer references node, b integer references node, seen integer, last real, primary key(a, b));
create table if not exists knows(app text primary key, text text, used real);
create table if not exists meaning(name text primary key, vector blob);
create table if not exists setting(name text primary key, value text);
"""
SURE = 3                    # visits before it may act on its own
VISIT, PRESS = 600, 20      # seconds before the same thing counts again
NEXT, SITTING = 300, 1800   # seconds within which one thing follows another; a longer break starts a new sitting
MONTH = 30 * 86400
ALIKE, MEANS, CLEAR = 88, 0.45, 0.12      # spelling out of 100; meaning, and its lead over the next best
BROWSER = re.compile(r"\s+[-–—]\s+(?:(?:personal|work|profile \d+)\s+[-–—]\s+)?(?:google chrome|microsoft\W*edge|mozilla firefox|firefox|brave|opera|vivaldi|zen browser|arc)$", re.I)
COUNTER = re.compile(r"^\(\d+\+?\)\s*")
IN_APP = re.compile(r"(?:click(?: on)?|press|hit|select|choose|open|go to|show(?: me)?|switch to|bring up|pull up) (?:the |my )?(?P<x>.+?)"
                    r"(?: (?:button|tab|page|menu|section))? (?:in|on|inside|from) (?:the |my )?(?P<app>.+)")
USUAL = re.compile(r"(?:(?:open|do|start|set up|launch|bring up|run|get|pull up) )?(?:(?:up|me) )?(?:my|the) (?:usual|normal|regular|everyday)"
                   r"(?: (?:stuff|apps?|setup|set up|things?|routine|workspace|windows|programs))?(?: (?:for|with|around) (?P<app>.+))?(?: up)?")


@dataclass(frozen=True)
class Node:
    id: int
    kind: str       # start | app | place | control
    app: str        # program file name, or the website
    name: str
    target: str     # what opens it; for a control, the program it lives in and its name
    seen: int


def site(url: str) -> str:
    return (urlsplit(url).hostname or "").removeprefix("www.")


def tidy_title(title: str) -> str:
    return COUNTER.sub("", BROWSER.sub("", title.replace("\u200b", ""))).strip()[:120]


class Graph:
    def __init__(self, db, lock):
        self.db, self.lock = db, lock
        self.db.executescript(SCHEMA)
        self.embed = None           # the sentence model, when it is loaded
        self._vectors: dict[str, np.ndarray] = {}
        self.app: tuple[int, float] | None = None           # the last app and control, and when
        self.control: tuple[int, float] | None = None
        with self.lock:
            old = "select id from node where kind<>'start' and ((seen<? and last<?) or last<?)"
            now = time.time()
            ids = [i for i, in self.db.execute(old, (SURE, now - MONTH, now - 6 * MONTH))]
            self._drop(ids)
            self._load()

    # ---- growing ----
    def _drop(self, ids: list[int]) -> None:
        for i in ids:
            self.db.execute("delete from edge where a=? or b=?", (i, i))
            self.db.execute("delete from node where id=?", (i,))
        self.db.commit()

    def _load(self) -> None:
        self.nodes: dict[int, Node] = {}
        self.sounds: dict[int, set[str]] = {}       # node -> how its name, and each part of it, sounds
        self.exact: dict[str, set[int]] = {}        # and back: a request in the same words needs no search
        self.out: dict[int, dict[int, int]] = {}    # node -> what follows it, and how often
        self.into: dict[int, dict[int, int]] = {}   # node -> what comes before it
        for r in self.db.execute("select id, kind, app, name, target, seen from node").fetchall():
            self._put(Node(*r))
        for a, b, n in self.db.execute("select a, b, seen from edge"):
            self.out.setdefault(a, {})[b] = self.into.setdefault(b, {})[a] = n

    def _put(self, n: Node) -> None:
        from .memory import sound
        old = self.nodes.get(n.id)
        self.nodes[n.id] = n
        if old and old.name == n.name:
            return
        for s in self.sounds.get(n.id, ()):
            self.exact[s].discard(n.id)
        parts = {n.name, *re.split(r"\s+[-–—|·:]\s+", n.name)}
        self.sounds[n.id] = {s for s in map(sound, parts) if len(s) >= 3}
        for s in self.sounds[n.id]:
            self.exact.setdefault(s, set()).add(n.id)

    def _touch(self, kind: str, app: str, name: str, target: str, now: float, gap: float) -> tuple[int, bool]:
        """Counts one use. Coming straight back to it is still the same use."""
        row = self.db.execute("select id, last from node where kind=? and app=? and target=?", (kind, app, target)).fetchone()
        if not row:
            i = self.db.execute("insert into node(kind, app, name, target, seen, last) values(?,?,?,?,1,?)",
                                (kind, app, name, target, now)).lastrowid
            self._put(Node(i, kind, app, name, target, 1))
            return i, True
        i, fresh = row[0], now - row[1] >= gap
        self.db.execute("update node set seen=seen+?, last=?, name=? where id=?", (int(fresh), now, name, i))
        self._put(Node(i, kind, app, name, target, self.nodes[i].seen + fresh))
        return i, fresh

    def _follow(self, a: int, b: int, now: float) -> None:
        if a != b:
            self.db.execute("insert into edge values(?,?,1,?) on conflict do update set seen=seen+1, last=excluded.last", (a, b, now))
            self.out.setdefault(a, {})[b] = self.into.setdefault(b, {})[a] = self.out.get(a, {}).get(b, 0) + 1

    def visit(self, app: str, name: str, opens: str = "", page: str = "", title: str = "", now: float | None = None) -> None:
        """The user is in this app. `page` is an address or folder inside it that can be opened again."""
        now = now or time.time()
        with self.lock:
            if not self.app or now - self.app[1] > SITTING:
                self.app = (self._touch("start", "", "start", "", now, 0)[0], now)
            i, _ = self._touch("app", app, name, opens, now, VISIT)
            last, then = self.app
            if i != last:
                if now - then < NEXT or self.nodes[last].kind == "start":
                    self._follow(last, i, now)
                self.control = None
            self.app = (i, now)
            if page and title:
                j, _ = self._touch("place", app, title, page, now, VISIT)
            self.db.commit()
        self._understand(i)
        if page and title:
            self._understand(j)

    def press(self, app: str, exe: str, name: str, now: float | None = None) -> None:
        now = now or time.time()
        with self.lock:
            i, fresh = self._touch("control", app, name, f"{exe}|{name}", now, PRESS)
            if self.control and now - self.control[1] < 30 and fresh:
                self._follow(self.control[0], i, now)
            self.control = (i, now)
            self.db.commit()
        self._understand(i)

    def forget(self) -> None:
        with self.lock:
            self.db.executescript("delete from edge; delete from node; delete from knows; delete from meaning;")
            self.app = self.control = None
            self._vectors.clear()
            self._load()

    # ---- meaning: worked out once, when something becomes a habit, and kept ----
    def use(self, embed, version: str) -> None:
        """Loads what was saved and works out the rest in the background, so no request ever waits for it."""
        self.embed = embed
        with self.lock:
            row = self.db.execute("select value from setting where name='meaning'").fetchone()
            if not row or row[0] != version:        # another model's numbers mean something else
                self.db.execute("delete from meaning")
                self.db.execute("insert into setting values('meaning', ?) on conflict do update set value=excluded.value", (version,))
            names = {n.name for n in self.nodes.values() if n.seen >= SURE}
            saved = {n: v for n, v in self.db.execute("select name, vector from meaning")}
            self.db.executemany("delete from meaning where name=?", [(n,) for n in saved if n not in names])
            self.db.commit()
            self._vectors = {n: np.frombuffer(v, np.float32) for n, v in saved.items() if n in names}
            missing = [n.id for n in self.nodes.values() if n.seen >= SURE and n.name not in self._vectors]

        def rest():
            for i in missing:
                self._understand(i)
        if missing:
            threading.Thread(target=rest, daemon=True, name="meaning").start()

    def _understand(self, i: int) -> None:
        n = self.nodes.get(i)
        if not self.embed or not n or n.seen < SURE or n.kind == "start" or n.name in self._vectors:
            return
        try:
            v = np.asarray(self.embed(clean(n.name) or n.name), np.float32)      # slow, so not while holding the lock
        except Exception:
            log.exception("meaning")
            return
        with self.lock:
            if i in self.nodes:         # not forgotten meanwhile
                self._vectors[n.name] = v
                self.db.execute("insert or replace into meaning values(?,?)", (n.name, v.tobytes()))
                self.db.commit()

    # ---- the switch survives a restart: a pause must not end by itself ----
    @property
    def paused(self) -> bool:
        with self.lock:
            row = self.db.execute("select value from setting where name='paused'").fetchone()
        return bool(row and row[0] == "1")

    @paused.setter
    def paused(self, on: bool) -> None:
        with self.lock:
            self.db.execute("insert into setting values('paused', ?) on conflict do update set value=excluded.value", (str(int(on)),))
            self.db.commit()

    # ---- answering ----
    def find(self, text: str, here: str = "", loose: bool = False) -> tuple[str, dict] | None:
        """The action for a request that matches a habit, or None when unsure. `loose` compares meaning, not wording."""
        from .memory import split
        t = TAIL.sub("", FILLER.sub("", clean(text) + " ").strip())
        apps = lambda n: n.kind == "app"
        if m := USUAL.fullmatch(t):
            start = self._best(m["app"], apps) if m["app"] else None
            if m["app"] and not start:
                return None
            chain = self.usual(start.id if start else None)
            return ("usual", {"ids": chain}) if chain else None
        if (m := IN_APP.fullmatch(t)) and (a := self._best(m["app"], apps)):
            hit = self._best(m["x"], lambda n: n.app == a.app and n.kind in ("control", "place"), loose)
            return ("habit", {"id": hit.id}) if hit else None
        verb, x = split(t)
        if not verb:
            return None
        hit = self._best(x, lambda n: n.kind in ("app", "place") and bool(n.target), loose) \
            or self._best(x, lambda n: n.kind == "control" and n.app == here, loose)
        return ("habit", {"id": hit.id}) if hit else None

    def _best(self, x: str, fits, loose: bool = False) -> Node | None:
        """The one that is meant. Two equally good ones are a question, unless one is used far more.
        The same words are looked up directly; only other wording needs a search."""
        from .memory import sound
        heard = sound(x)
        if len(heard) < 3:
            return None
        use = lambda n: n.seen >= SURE and fits(n)
        if loose:
            if not self.embed:
                return None
            v = self.embed(x)
            with self.lock:         # one without a fingerprint yet simply waits its turn
                known = [(n, self._vectors[n.name]) for n in self.nodes.values() if n.name in self._vectors and use(n)]
            ranked = [(float(s), n.seen, n) for s, (n, _) in zip(np.stack([k for _, k in known]) @ v, known)] if known else []
            need, clear = MEANS, CLEAR
        else:
            with self.lock:
                same = [n for i in self.exact.get(heard, ()) if use(n := self.nodes[i])]
                if not same and len(heard) < 5:
                    return None         # too short to guess at
                nodes = [] if same else [(n, self.sounds[n.id]) for n in self.nodes.values() if use(n)]
            ranked = [(100, n.seen, n) for n in same] or \
                [(max((fuzz.ratio(heard, s) for s in parts), default=0), n.seen, n) for n, parts in nodes]
            need, clear = ALIKE, 4
        ranked.sort(key=lambda r: r[:2], reverse=True)
        if not ranked or ranked[0][0] < need:
            return None
        rivals = [r for r in ranked[1:] if ranked[0][0] - r[0] < clear]
        top = max([ranked[0], *rivals], key=lambda r: r[1])
        return top[2] if all(top[1] >= 2 * r[1] for r in [ranked[0], *rivals] if r is not top) else None

    def usual(self, start: int | None = None) -> list[int]:
        """The apps the user habitually turns to, one after another, from an app or from sitting down at the PC."""
        at = start or next((n.id for n in self.nodes.values() if n.kind == "start"), 0)
        chain = [start] if start else []
        while len(chain) < 5:
            out = dict(self.out.get(at, {}))
            best = max((b for b in out if b not in chain and self.nodes[b].target), key=out.get, default=None)
            if best is None or out[best] < SURE or out[best] < 0.35 * sum(out.values()):
                break
            chain.append(best)
            at = best
        return chain if len(chain) > (1 if start else 0) else []

    def before(self, id: int) -> int | None:
        """The control nearly always pressed just before this one: what opens the menu it is in."""
        into = {a: n for a, n in dict(self.into.get(id, {})).items() if self.nodes[a].kind == "control"}
        best = max(into, key=into.get, default=None)
        return best if best and into[best] >= SURE and into[best] >= 0.6 * self.nodes[id].seen else None

    def hint(self, goal: str = "", app: str = "") -> str:
        """What a model should know of the user's habits, for this app and this request only."""
        from .memory import sound
        with self.lock:
            nodes = list(self.nodes.values())
        lines = []
        if app:
            used = sorted((n for n in nodes if n.kind == "control" and n.app == app and n.seen >= SURE), key=lambda n: -n.seen)[:12]
            if used:
                lines.append("Controls the user often uses here: " + ", ".join(f"{n.name} ({n.seen}x)" for n in used))
                pairs = sorted(((k, a, b) for a in (n.id for n in used) for b, k in dict(self.out.get(a, {})).items()
                                if k >= SURE and self.nodes[b] in used),
                               reverse=True)[:6]
                if pairs:
                    lines.append("Usually one after the other: " + "; ".join(f"{self.nodes[a].name} then {self.nodes[b].name}" for _, a, b in pairs))
        words = {sound(w) for w in clean(goal).split() if len(w) >= 4}
        fits = [(sum(any(fuzz.ratio(w, s) >= 88 for s in map(sound, clean(n.name).split())) for w in words), n.seen, n.id)
                for n in nodes if n.kind in ("app", "place") and n.target and n.seen >= 2]
        for _, _, i in sorted((f for f in fits if f[0]), reverse=True)[:3]:
            lines.append(f"The user often opens “{self.nodes[i].name}”: {self.nodes[i].target}")
        return "\n".join(lines)

    def summary(self) -> str:
        with self.lock:
            nodes = list(self.nodes.values())
        count = {k: sum(n.kind == k for n in nodes) for k in ("app", "place", "control")}
        if not count["app"]:
            return ""
        top = sorted((n for n in nodes if n.kind == "app"), key=lambda n: -n.seen)[:5]
        sure = sum(n.seen >= SURE and n.kind != "start" for n in nodes)
        return (f"From watching: {count['app']} apps and sites, {count['place']} pages and folders, {count['control']} buttons. "
                f"{sure} are habits I can use. Most used: {', '.join(n.name for n in top)}.")
