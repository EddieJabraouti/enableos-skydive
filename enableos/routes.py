"""Jobs that worked, kept as routes: what was pressed, by name, and what the screen showed at the end.

A route runs on this PC without any model. Things are looked up by name each time, so it survives a moved window or an unread
count. Whatever it cannot find or confirm is handed to the model, and the way that works then replaces it.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field

from rapidfuzz import fuzz

from .catalog import squash, words

SCHEMA = """
create table if not exists route(id integer primary key, app text, goal text, steps text, expect text, ok integer, bad integer, last real);
create table if not exists called(route integer references route, said text, primary key(route, said));
"""
MOST, CLOSE = 6, 85         # steps in a route; how alike two spoken words must sound, out of 100
# How a thing is asked for, and what sort of thing it is, says nothing about which one.
GO = set("go to open take me into show switch bring up pull head over jump navigate click press select choose tap get the a an my in on "
         "at of for from with please can could you would i want need hey ok okay just and".split())
SORT = set("server channel page tab app website site chat button section folder window screen menu".split())
# Requests that mean something else each time they are made.
MOMENT = set("this that it these those first second third last next previous latest newest new another other random here there again more back "
             "current top bottom one ones him her them today tomorrow yesterday everything all every each something whatever same different "
             "not don't dont never without except until".split())
COUNTS = set("mention mentions unread new message messages notification notifications minute minutes hour hours second seconds day days week weeks "
             "month months year years view views ago".split())


def meant(text: str, app: str = "") -> tuple[list[str], bool] | None:
    """The words that say which one, and whether the app was named. None when it depends on the moment."""
    ws = [w for w in words(text)]
    if not ws or MOMENT & set(ws):
        return None
    own = set(words(re.sub(r"\.(?:exe|com|org|net|io|tv)$", "", app)))
    return [w for w in ws if w not in GO and w not in SORT and w not in own], bool(own & set(ws))


def alike(a: list[str], b: list[str]) -> float:
    """0, or how well the two agree. Every word has to: "mute the hangout" is not "the hangout"."""
    from .memory import sound
    if not a or not b or [w for w in a if w.isdigit()] != [w for w in b if w.isdigit()]:
        return 0
    if len(a) == len(b):
        each = [fuzz.ratio(sound(x), sound(y)) for x, y in zip(a, b)]
        if min(each) >= CLOSE:
            return min(each)
    whole = fuzz.ratio(sound("".join(a)), sound("".join(b)))
    return whole if whole >= 92 else 0


def same_request(heard: str, goal: str, app: str = "") -> bool:
    """The model words a job its own way and adds where it is. What this PC heard is the same request if all of it is in there."""
    from .memory import sound
    m = meant(heard, app)
    return bool(m and m[0]) and named(m[0], goal)


def named(said: list[str], text: str) -> bool:
    """Is every one of these words in the text, give or take the spelling?"""
    from .memory import sound
    there = [sound(w) for w in words(text)]
    joined = "".join(there)
    return all(sound(w) in joined if len(w) > 3 else sound(w) in there for w in said if not any(fuzz.ratio(sound(w), x) >= CLOSE for x in there))


def plain(name: str) -> str:
    """A name without what changes from day to day: "3 mentions, the hangout" is the hangout."""
    return "".join(w for w in words(name) if not w[0].isdigit() and w not in COUNTS) or squash(name)


def locate(snap, step: dict):
    """The one thing on screen this step is about, or None."""
    those = [e for e in snap.elements if not step["kind"] or e.kind == step["kind"]]
    name = plain(step["name"])
    for fits in (lambda e: e.name == step["name"], lambda e: plain(e.name) == name,
                 lambda e: len(name) >= 12 and fuzz.ratio(plain(e.name), name) >= 90):
        found = [e for e in those if fits(e)]
        if len(found) > 1 and step.get("area"):
            found = [e for e in found if plain(e.area) == plain(step["area"])]
        if found:
            return found[0] if len(found) == 1 else None
    return None


def arrived(snap, app: str, expect: dict) -> bool:
    """Does the screen look the way it did when the job was done?"""
    if app != expect["app"]:
        return False
    if expect["title"]:
        return fuzz.ratio(plain(snap.title), expect["title"]) >= 90
    names = {plain(e.name) for e in snap.elements}
    return sum(m in names for m in expect["marks"]) * 2 >= len(expect["marks"]) > 0


def expectation(start, end, app: str) -> dict | None:
    """What tells the end from the start. None when nothing does, because then a replay could not be checked."""
    was = {plain(e.name) for e in start.elements}
    marks = [m for m in dict.fromkeys(plain(e.name) for e in end.elements if 2 < len(e.name) <= 60) if m not in was][:6]
    title = plain(end.title) if plain(end.title) != plain(start.title) or start.hwnd != end.hwnd else ""
    return {"app": app, "title": title, "marks": marks} if title or marks else None


@dataclass
class Route:
    id: int
    app: str            # where it starts
    goal: str
    steps: list
    expect: dict
    ok: int
    bad: int
    called: list[str] = field(default_factory=list)

    def way(self) -> str:
        """In words, for a model."""
        one = lambda tool, a: (f"click “{a['name'][:50]}”" + (f" in {a['area'][:40]}" if a.get("area") else "")) if tool == "find" \
            else f"{tool.replace('_', ' ')} {next((v for v in a.values()), '')}"[:90]
        return ", then ".join(one(t, a) for t, a in self.steps)


class Routes:
    def __init__(self, db, lock):
        self.db, self.lock = db, lock
        db.executescript(SCHEMA)
        self._load()

    def _load(self) -> None:
        self.db.commit()
        names: dict[int, list[str]] = {}
        for i, said in self.db.execute("select route, said from called"):
            names.setdefault(i, []).append(said)
        every = {i: Route(i, app, goal, json.loads(steps), json.loads(expect), ok, bad, names.get(i, [goal])) for i, app, goal, steps, expect, ok, bad
                      in self.db.execute("select id, app, goal, steps, expect, ok, bad from route")}
        self.known = {i: r for i, r in every.items() if r.ok > r.bad}
        self.unsure = {i: r for i, r in every.items() if i not in self.known}       # worked once, but nothing showed it was the right thing

    def find(self, text: str, here) -> Route | None:
        """`here()` names the app in front; it is only asked when something might fit. From elsewhere the app has to be named."""
        hits, app = [], None
        for r in list(self.known.values()):
            if not (m := meant(text, r.app)):
                continue
            best = max((alike(m[0], n[0]) for c in r.called if (n := meant(c, r.app))), default=0)
            if best:
                app = here() if app is None else app
                if r.app == app or m[1]:
                    hits.append((best, r.app == app, r))
        hits.sort(key=lambda h: h[:2], reverse=True)
        return hits[0][2] if hits and (len(hits) == 1 or hits[0][:2] != hits[1][:2]) else None

    def learn(self, goal: str, said: str, app: str, steps: list, expect: dict | None) -> int | None:
        """Keeps a job that worked. A shorter way to the same thing replaces a longer one, and any way replaces one that failed.
        When what was asked for is not named by what was pressed or where it ended, a model may have picked the wrong thing: that way
        is only used once it has worked the same twice."""
        if not app or not steps or len(steps) > MOST or not expect:
            return None
        ended = " ".join([expect["title"], *expect["marks"], *(str(v) for _, a in steps for v in a.values())])
        names = [c for c in dict.fromkeys((said, goal)) if (m := meant(c, app)) and m[0]
                 and (c == goal or same_request(c, goal, app) or named(m[0], ended))]
        if not names:
            return None
        sure = named(meant(names[0], app)[0], ended)
        with self.lock:
            old = next((r for r in [*self.known.values(), *self.unsure.values()] if r.app == app and any(
                (n := meant(c, app)) and alike(meant(x, app)[0], n[0]) for c in r.called for x in names)), None)
            now, js = time.time(), json.dumps(steps)
            if not old:
                i = self.db.execute("insert into route(app, goal, steps, expect, ok, bad, last) values(?,?,?,?,?,0,?)",
                                    (app, names[0], js, json.dumps(expect), int(sure), now)).lastrowid
            else:
                i = old.id
                twice = [a.get("name", a) for _, a in steps] == [a.get("name", a) for _, a in old.steps]
                if i in self.unsure or old.bad or sure and len(steps) < len(old.steps):
                    self.db.execute("update route set steps=?, expect=?, ok=?, bad=0, last=? where id=?",
                                    (js, json.dumps(expect), int(sure or twice), now, i))
            self.db.executemany("insert or ignore into called values(?,?)", [(i, c) for c in names])
            self._load()
        return i

    def judge(self, id: int, good: bool) -> None:
        with self.lock:
            self.db.execute(f"update route set {'ok=min(ok+1, 5), bad=0' if good else 'bad=bad+1, ok=min(ok, 2)'}, last=? where id=?", (time.time(), id))
            gone = self.db.execute("select 1 from route where id=? and bad >= ok", (id,)).fetchone()
        if gone:
            self.forget(id)
        with self.lock:
            self._load()

    def forget(self, id: int | None = None) -> None:
        with self.lock:
            for table, key in (("called", "route"), ("route", "id")):
                self.db.execute(f"delete from {table}" + (f" where {key}=?" if id is not None else ""), (id,) if id is not None else ())
            self._load()

    def hint(self, goal: str, app: str) -> str:
        """Ways that worked before and share a word with this job."""
        from .memory import sound
        m = meant(goal, app)
        mine = {sound(w) for w in (m[0] if m else words(goal)) if len(w) >= 3 and w not in GO and w not in SORT}
        fits = [(sum(w in sound("".join(r.called)) for w in mine), r.ok, r) for r in self.known.values() if r.app == app]
        fits = sorted((f for f in fits if f[0]), key=lambda f: f[:2], reverse=True)[:3]
        return "\n".join(f"“{r.goal[:80]}” worked before like this: {r.way()}" for _, _, r in fits)
