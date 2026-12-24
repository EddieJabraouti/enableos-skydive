"""What the user has taught, kept on this PC as a small graph in SQLite.

    phrase  --link(score)-->  routine

A phrase is something the user says, stored by how it sounds. A routine is a node holding the whole list of
steps to run. Several phrases can lead to one routine. A link gains score when its routine runs and the user
lets it stand, loses score when it fails or is corrected, and stops being used at zero.
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from rapidfuzz import fuzz

from .catalog import squash
from .graph import Graph
from .reflex import FILLER, TAIL, clean
from .routes import Routes
from .tally import Tally

SCHEMA = """
create table if not exists phrase(id integer primary key, verb text, sound text, said text, unique(verb, sound));
create table if not exists routine(id integer primary key, goal text, steps text unique, made real, used real,
                                   runs integer default 0);
create table if not exists link(phrase integer references phrase, routine integer references routine,
                                score integer, primary key(phrase, routine));
create table if not exists note(app text primary key, text text, used real);
"""
OPENING = re.compile(r"(?:i (?:want|wanna|would like) (?:to )?)?(?:open(?: up)?|launch|start(?: up)?|run|play|load(?: up)?|"
                     r"fire up|bring up|pull up|boot up|go to|take me to|get on|hop on|put on|join) "
                     r"(?:the |my |a |some )?(?:game )?(?P<x>.+?)(?: (?:app|game|website|page))?")
PLATFORM = re.compile(r" (?:on|in|from|with) (?:roblox|steam|epic|xbox|chrome|firefox|brave|edge|youtube)$")
ALIKE, LEAD, SHORT = 84, 3, 6
TOP = 5
SITE = re.compile(r"\b[\w-]+\.(?:com|org|net|io|tv|gov|edu)\b", re.I)
# A request made only of these names nothing, so it cannot stand for one fixed place: "play" is not a chess game.
VAGUE = set("play start stop open run go do watch show put launch load continue resume keep again now next back it this that the a an "
            "my me some something one thing video song music track page from beginning on to in of please and over".split())


def vague(said: str) -> bool:
    return all(w in VAGUE for w in clean(said).split())


def misfiled(app: str, text: str) -> bool:
    """A manual that only talks about another website was written while the wrong page was in front."""
    sites = {s.lower() for s in SITE.findall(text)}
    return bool(sites) and app.lower() not in sites and app.lower().split(".")[-2 if "." in app else 0] not in text.lower()


def sound(text: str) -> str:
    """Spelling with the differences you cannot hear removed: "blocks fruits" and "Blox Fruits" come out equal."""
    s = squash(text)
    for a, b in (("ph", "f"), ("ck", "k"), ("x", "ks"), ("q", "k"), (r"c(?=[eiy])", "s"), ("c", "k"), ("z", "s"),
                 ("y", "i"), (r"(.)\1+", r"\1")):
        s = re.sub(a, b, s)
    return s


def split(text: str) -> tuple[str, str]:
    """("open", "blocks fruits"), or ("", whole request) when it is not about opening something."""
    t = TAIL.sub("", FILLER.sub("", clean(text) + " ").strip())
    if m := OPENING.fullmatch(t):
        return "open", PLATFORM.sub("", m["x"])
    return "", t


@dataclass
class Routine:
    id: int
    goal: str
    steps: list
    said: str
    verb: str
    sound: str
    score: int


class Memory:
    def __init__(self, path: Path | str):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.executescript(SCHEMA)
        self.graph = Graph(self.db, self.lock)
        self.routes = Routes(self.db, self.lock)
        self.tally = Tally(self.db, self.lock)
        self._load()

    def _load(self) -> None:
        self.db.commit()
        rows = self.db.execute("select r.id, r.goal, r.steps, p.said, p.verb, p.sound, l.score from link l "
                               "join phrase p on p.id = l.phrase join routine r on r.id = l.routine "
                               "where l.score > 0 order by l.score desc, r.made desc").fetchall()
        self.known = [Routine(i, g, json.loads(s), *rest) for i, g, s, *rest in rows if not vague(rest[0])]
        self.exact = {(r.verb, r.sound): r.id for r in reversed(self.known)}        # the best one wins

    def recall(self, text: str, exact: bool = True) -> int | None:
        """The routine for this phrase, however it was transcribed. None when unsure."""
        verb, x = split(text)
        heard = sound(x)
        if exact:
            return self.exact.get((verb, heard))
        known = [r for r in self.known if r.verb == verb]
        if len(heard) < SHORT:
            return None
        ranked = sorted(((fuzz.ratio(heard, r.sound), r.id) for r in known if len(r.sound) >= SHORT), reverse=True)
        need = ALIKE if verb else 92
        if not ranked or ranked[0][0] < need:
            return None
        top, best = ranked[0]
        return None if any(i != best and top - s < LEAD for s, i in ranked) else best

    def get(self, id: int) -> Routine | None:
        return next((r for r in self.known if r.id == id), None)

    def learn(self, said: str, steps: list, goal: str) -> int:
        """Links the phrase to these steps. Whatever the phrase led to before is dropped: this is the correction."""
        verb, x = split(said)
        with self.lock:
            self.db.execute("insert or ignore into phrase(verb, sound, said) values(?,?,?)", (verb, sound(x), x))
            p = self.db.execute("select id from phrase where verb=? and sound=?", (verb, sound(x))).fetchone()[0]
            js = json.dumps(steps)
            self.db.execute("insert or ignore into routine(goal, steps, made) values(?,?,?)", (goal, js, time.time()))
            r = self.db.execute("select id from routine where steps=?", (js,)).fetchone()[0]
            self.db.execute("update link set score=0 where phrase=? and routine<>?", (p, r))
            self.db.execute("insert into link values(?,?,2) on conflict do update set score=2", (p, r))
            self._load()
        return r

    def notes(self, app: str) -> str:
        """What is known about using this app or website: its layout and rules, or a lesson."""
        with self.lock:
            row = self.db.execute("select text from knows where app=?", (app,)).fetchone()
        return row[0] if row and not misfiled(app, row[0]) else ""

    def save_notes(self, app: str, text: str) -> None:
        if misfiled(app, text):
            return
        with self.lock:
            self.db.execute("insert into knows values(?,?,?) on conflict do update set text=excluded.text, used=excluded.used",
                            (app, text, time.time()))
            self.db.commit()

    def judge(self, id: int, good: bool) -> None:
        with self.lock:
            self.db.execute("update link set score=min(?, score+?) where routine=? and score>0", (TOP, 1 if good else -1, id))
            self.db.execute("update routine set runs=runs+1, used=? where id=?", (time.time(), id))
            self._load()

    def forget(self, id: int | None = None) -> None:
        """One routine, or everything. Really deleted, not hidden."""
        with self.lock:
            if id is None:
                self.db.executescript("delete from link; delete from routine; delete from phrase; delete from note;")
                self.graph.forget()
                self.routes.forget()
                self.tally.forget()
            else:
                self.db.execute("delete from link where routine=?", (id,))
                self.db.execute("delete from routine where id=?", (id,))
                self.db.execute("delete from phrase where id not in (select phrase from link)")
            self._load()
            self.db.execute("vacuum")
