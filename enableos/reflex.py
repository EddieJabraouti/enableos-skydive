"""The decider: turns a transcript into actions in a few milliseconds, with no cloud model.

Three layers, strictest first:
1. Fixed phrasings: volume, theme, media, shortcuts.
2. Action + object: a verb, plus a thing that really exists right now (an installed app, an open window,
   a control on screen). New apps and new screens work without new rules.
3. Meaning (semantic.py): only for a whole request nothing above understood.

It only claims a clause it understands completely. Anything else is left in `rest` for the realtime
model. Confirmations are decided in actions.py, whichever lane asks.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import media
from .catalog import FOLDERS, SETTINGS, Catalog, score, words


@dataclass(frozen=True)
class Call:
    tool: str
    args: tuple = ()

    @property
    def kwargs(self) -> dict:
        return dict(self.args)


def call(tool: str, **kw) -> Call:
    return Call(tool, tuple(kw.items()))


@dataclass
class Plan:
    calls: list[Call] = field(default_factory=list)
    rest: str = ""

    @property
    def complete(self) -> bool:
        return bool(self.calls) and not self.rest


FILLER = re.compile(
    r"^(?:(?:real quick|really quick|quickly|quick|hey|ok|okay|alright|so|um|uh|and|then|also|now|just|please|"
    r"can you|could you|would you|will you|go ahead and|i want you to|i need you to|let'?s|aria|"
    r"computer)\s+)+")
TAIL = re.compile(r"(?:\s+(?:please|for me|real quick|right now|now|thanks|thank you))+$")
# A correction or negation anywhere changes what earlier words meant: leave it all to the model.
RETHINK = re.compile(r"\b(?:no wait|wait|actually|never ?mind|i mean|scratch that|instead|don'?t|do not|"
                     r"not|unless|if|when|after|before|without|except)\b")
SEPARATOR = re.compile(r"\s+(?:and then|then|and also|and)\s+")
EARLY = {"open", "open_game_files", "set_theme", "set_volume", "media"}

UNITS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
    "sixteen seventeen eighteen nineteen".split())}
TENS = {w: (i + 2) * 10 for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split())}

OPEN = r"(?:open(?: up)?|launch|start|run|fire up|bring up|pull up|go to|switch to|show me|show)"
VERB = r"(?:make|set|turn|switch|put|change|enable|use|activate|go)"
PC = r"(?:(?:my|the|this) )?(?:(?:pc|p c|computer|windows|system|laptop|everything) )?"
THEME = re.compile(rf"(?:(?P<verb>{VERB}) )?(?P<onoff>on |off )?{PC}(?:to |into |in |on )?"
                   rf"(?P<mode>dark|light)(?P<noun> ?mode| theme)?(?P<tail> on| off)?")
VOLUME = re.compile(r"(?:(?:set|turn|put|change|make) )?(?:the |my )?(?:volume|sound)(?: up| down)? (?:to|at) (?P<n>.+?)"
                    r"(?: ?percent| per cent)?")
STEP = re.compile(r"(?:turn (?P<a>up|down) (?:the |my )?(?:volume|sound)|(?:turn )?(?:the |my )?(?:volume|sound) (?P<b>up|down)|"
                  r"(?:turn it|make it) (?P<c>up|down|louder|quieter))")
MUTE = re.compile(r"(?P<un>un ?)?mute(?: (?:the |my )?(?:sound|volume|audio|pc|computer))?")
MEDIA = [(re.compile(p), a) for p, a in (
    (r"pause(?: (?:the |my |this )?(?:music|song|video|track|it))?", "pause"),
    (r"(?:resume|play|unpause)(?: (?:the |my |this )?(?:music|song|video|track))?", "play"),
    (r"(?:next|skip)(?: (?:the |this )?(?:song|track))?", "next"),
    (r"(?:previous|last) (?:song|track)", "previous"))]
WINDOW = re.compile(r"(?P<a>minimi[sz]ed?|maximi[sz]ed?|close)(?: (?:this|the|that|current))?(?: window| it)?")
SNAP = re.compile(r"(?:snap|move|put) (?:this|the|it)(?: window)? (?:to |on )?(?:the )?(?P<side>left|right)(?: side)?")
DESKTOP = re.compile(r"(?:show(?: me)? (?:the |my )?desktop|minimi[sz]e everything|minimi[sz]e all(?: windows)?)")
SCROLL = re.compile(r"scroll (?P<d>up|down)(?: (?P<far>a lot|more))?")
SEARCH = re.compile(r"(?:google|search (?:the web|google|online) for|web search(?: for)?) (?P<q>.+)")
SITE = re.compile(rf"{OPEN} (?P<s>[a-z0-9 -]+?)(?: dot |\.)(?P<t>com|org|net|io|dev|ai|tv|gov|edu)")
FILES = re.compile(rf"{OPEN} (?:the |my )?(?P<g>.+?)(?:'?s)? (?:(?:system|game|install|installation|local|steam) )?"
                   r"(?:files?|folder|directory|install location)")
TARGET = re.compile(rf"{OPEN} (?:the |my |up )?(?P<t>.+?)(?: (?:app|application|program|game))?")


TYPE = re.compile(r"type (?:in )?(?:the words? )?(?P<x>.+)")
THEN_PRESS = re.compile(r" (?:and|then) (?:press|hit) ")
PRESS = re.compile(r"(?:press|hit)(?: the)? (?P<k>.+?)(?: keys?)?")
KEYNAMES = {"control": "ctrl", "escape": "esc", "page down": "pagedown", "page up": "pageup", "windows": "win",
            "return": "enter", "up arrow": "up", "down arrow": "down", "left arrow": "left", "right arrow": "right"}
KEYS = {"ctrl", "alt", "shift", "win", "enter", "esc", "tab", "space", "backspace", "delete", "home", "end", "pagedown",
        "pageup", "up", "down", "left", "right", *(f"f{i}" for i in range(1, 13))}
ON_WINDOW = re.compile(r"(?P<a>close|quit|exit|kill|minimi[sz]e|hide|maximi[sz]e|restore|full ?screen)(?: down)? "
                       r"(?:the |my )?(?P<t>.+?)(?: (?:app|window|program))?")
WINDOW_VERB = {"quit": "close", "exit": "close", "kill": "close", "hide": "minimize", "fullscreen": "maximize"}
SNAP_APP = re.compile(r"(?:snap|move|put) (?:the |my )?(?P<t>.+?)(?: window)? (?:to |on )?(?:the )?(?P<s>left|right)(?: side)?")
CLICK = re.compile(r"(?:click|press|tap|hit|select|choose|check|uncheck|tick|untick|toggle|expand)(?: on)? "
                   r"(?:the |my )?(?P<t>.+?)(?: (?:button|tab|link|icon|menu|checkbox|box|option|item|field))?")
SHORTCUTS = {
    "copy": "copy|copy (?:that|this|it)", "paste": "paste|paste (?:that|this|it)(?: here)?", "cut": "cut (?:that|this|it)",
    "undo": "undo|undo (?:that|this|it)", "redo": "redo|redo (?:that|this|it)", "save": "save|save (?:that|this|it|the file)",
    "select all": "select (?:all|everything)", "find": "find on (?:this|the) page",
    "new tab": "(?:open )?(?:a )?new tab", "close tab": "close (?:this|the|that) tab",
    "reopen tab": "reopen (?:the |that |my )?(?:last )?(?:closed )?tab", "next tab": "next tab",
    "previous tab": "(?:previous|last) tab", "refresh": "(?:refresh|reload)(?: (?:the|this) page| this| it)?",
    "back": "go back(?: a page)?", "forward": "go forward(?: a page)?", "zoom in": "zoom in", "zoom out": "zoom out"}
SHORTCUTS = {k: re.compile(v) for k, v in SHORTCUTS.items()}
SCREENSHOT = re.compile(r"(?:take|grab|get)(?: me)? a screen ?shot|screen ?shot(?: this| that)?")
LOCK = re.compile(r"lock (?:the |my |this )?(?:pc|p c|computer|screen|laptop)")


def spoken_keys(s: str) -> str | None:
    """"control shift t" -> "ctrl+shift+t"; None when any word is not a key."""
    for name, key in KEYNAMES.items():
        s = re.sub(rf"\b{name}\b", key, s)
    parts = re.split(r"[ +-]+", s.replace(" plus ", " "))
    plain = [p for p in parts if p not in KEYS]
    ok = len(parts) <= 4 and (not plain or (len(plain) == 1 and len(plain[0]) == 1 and len(parts) > 1))
    return "+".join(parts) if ok else None


def clean(text: str) -> str:
    text = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text)     # the recogniser glues words: "OpenBrave"
    t = re.sub(r"[^a-z0-9.%' -]", " ", text.lower().replace("’", "'"))
    t = re.sub(r"\.(?=\s|$)", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def number(s: str) -> int | None:
    s = s.replace("%", "").replace("-", " ").strip()
    if s.isdigit():
        return int(s)
    if s in ("max", "maximum", "full", "a hundred", "one hundred", "hundred"):
        return 100
    if s in ("half",):
        return 50
    parts = s.split()
    if len(parts) == 1:
        return UNITS.get(s, TENS.get(s))
    if len(parts) == 2 and parts[0] in TENS and 0 < UNITS.get(parts[1], 0) < 10:
        return TENS[parts[0]] + UNITS[parts[1]]
    return None


class Reflex:
    """`screen()` gives the names of controls now visible; `is_open(name)` says if such a window exists."""

    def __init__(self, catalog: Catalog, screen=lambda: [], is_open=lambda name: False, semantic=None,
                 learned=lambda text, exact: None, habits=lambda text, loose: None):
        self.habits = habits        # what ordinary use has shown: request -> (tool, arguments)
        self.learned = learned      # what the user has taught: phrase -> routine id
        self.catalog, self.screen, self.is_open, self.semantic = catalog, screen, is_open, semantic
        self.names = [" ".join(words(e.name)) for e in catalog.entries]

    def parse(self, text: str) -> Plan:
        t = clean(text)
        if RETHINK.search(t):
            return Plan(rest=text.strip())
        self.raw = text
        plan = Plan()
        while t:
            t = FILLER.sub("", t + " ").strip()
            if not t.startswith("type "):       # "thank you" may be part of what to type
                t = TAIL.sub("", t)
            if not t:
                break
            # Longest reading first, so a name containing "and" beats splitting on it.
            cuts = [(len(t), len(t))] + [m.span() for m in reversed(list(SEPARATOR.finditer(t)))]
            for end, nxt in cuts:
                part = t[:end]
                hit = self.clause(part if part.startswith("type ") else TAIL.sub("", part))
                if hit:
                    plan.calls.append(hit)
                    t = t[nxt:]
                    break
            else:
                plan.rest = t
                break
        return plan

    def understand(self, text: str) -> Plan:
        """`parse`, plus the semantic layer for whatever is left once the user has finished."""
        plan = self.parse(text)
        if not plan.rest or not self.semantic or RETHINK.search(clean(text)):
            return plan
        # One part at a time, so nothing said is ever dropped: what stays unclear goes to the model.
        while plan.rest:
            cut = SEPARATOR.search(plan.rest)
            c = self.meaning(plan.rest[:cut.start()] if cut else plan.rest)
            if not c:
                break
            after = self.parse(plan.rest[cut.end():]) if cut else Plan()
            plan = Plan([*plan.calls, c, *after.calls], after.rest)
        return plan

    def meaning(self, t: str) -> Call | None:
        t = clean(t)
        if c := self.semantic.classify(t):
            return c
        ws = t.split()
        for n in range(min(6, len(ws)), 0, -1):         # the longest name wins: "rainbow six siege"
            for i in range(len(ws) - n + 1):
                name = " ".join(ws[i:i + n])
                e = self.catalog.resolve(name, threshold=95) if len(name) > 2 else None
                if not e:
                    continue
                before = [w for w in ws[:i] if w not in ("the", "my", "some")] if i else []
                c = self.semantic.classify(" ".join([*before, "the app", *ws[i + n:]]), e.name)
                if c and c.tool == "window":
                    return c if self.is_open(e.name) else None
                return c
        return self.habit(t, True)

    def early(self, partial: str) -> list[Call]:
        """Calls that are already certain mid-sentence, because a separator closed their clause."""
        t = clean(partial)
        seps = list(SEPARATOR.finditer(t + " "))
        if not seps or RETHINK.search(t):
            return []
        head = t[:seps[-1].start()]
        # "launch command and" may still become "command and conquer".
        if any(" and " in n and head.endswith(n.split(" and ")[0]) for n in self.names):
            return []
        plan = self.parse(head)
        if not plan.complete:
            return []
        out = []
        for c in plan.calls:
            if c.tool not in EARLY:
                break
            out.append(c)
        return out

    def clause(self, t: str) -> Call | None:
        """Taught phrases come first. One that only sounds similar waits until nothing else fits."""
        if (i := self.learned(t, True)) is not None:
            return call("replay", id=i)
        if c := self.fixed(t) or self.on_object(t) or self.target(t):
            return c
        i = self.learned(t, False)
        if i is not None:
            return call("replay", id=i)
        return self.habit(t, False)

    def habit(self, t: str, loose: bool) -> Call | None:
        found = self.habits(t, loose)
        return call(found[0], **{k: tuple(v) if isinstance(v, list) else v for k, v in found[1].items()}) if found else None

    def on_object(self, t: str) -> Call | None:
        """An action verb plus something that exists: an open window, or a control on screen."""
        if m := TYPE.fullmatch(t):
            return None if THEN_PRESS.search(t) else call("type_text", text=self.as_said(m["x"]))
        if (m := PRESS.fullmatch(t)) and (keys := spoken_keys(m["k"])):
            return call("press_keys", keys=keys)
        if m := SNAP_APP.fullmatch(t):
            return call("window", action="snap_" + m["s"], app=m["t"]) if self.is_open(m["t"]) else None
        if (m := ON_WINDOW.fullmatch(t)) and self.is_open(m["t"]):
            verb = m["a"].replace(" ", "").replace("ise", "ize")
            return call("window", action=WINDOW_VERB.get(verb, verb), app=m["t"])
        if m := CLICK.fullmatch(t):
            return self.control(m["t"])
        return None

    def control(self, name: str) -> Call | None:
        """The one control on screen with that name. Two equal matches is a question, not an answer."""
        ranked = sorted({(score(name, n), n) for n in self.screen() if len(words(n)) <= len(words(name)) + 3}, reverse=True)
        if not ranked or ranked[0][0] < 93 or (len(ranked) > 1 and ranked[0][0] - ranked[1][0] < 1):
            return None
        return call("click_named", name=ranked[0][1])

    def as_said(self, text: str) -> str:
        """Dictation keeps the capitals and punctuation that matching throws away."""
        body = r"[^\w']+".join(re.escape(w) for w in text.split())
        m = re.search(body, self.raw.replace("’", "'"), re.I)
        return m[0] if m else text

    def fixed(self, t: str) -> Call | None:
        for name, rx in SHORTCUTS.items():
            if rx.fullmatch(t):
                return call("shortcut", name=name)
        if SCREENSHOT.fullmatch(t):
            return call("screenshot")
        if LOCK.fullmatch(t):
            return call("lock")
        if m := THEME.fullmatch(t):
            if m["noun"] or (m["verb"] and m["verb"] != "go"):
                off = "off" in (m["onoff"] or "") + (m["tail"] or "")
                return call("set_theme", mode="light" if (m["mode"] == "dark") == off else "dark")
        if (m := VOLUME.fullmatch(t)) and (n := number(m["n"])) is not None and n <= 100:
            return call("set_volume", level=n)
        if m := STEP.fullmatch(t):
            up = (m["a"] or m["b"] or m["c"]) in ("up", "louder")
            return call("set_volume", change=10 if up else -10)
        if m := MUTE.fullmatch(t):
            return call("set_volume", mute=not m["un"])
        if media.RESTART.fullmatch(t):
            return call("media", action="restart")
        for rx, action in MEDIA:
            if rx.fullmatch(t):
                return call("media", action=action)
        if DESKTOP.fullmatch(t):
            return call("window", action="show_desktop")
        if m := WINDOW.fullmatch(t):
            return call("window", action=re.sub(r"i[sz]ed?$", "ize", m["a"]))
        if m := SNAP.fullmatch(t):
            return call("window", action="snap_" + m["side"])
        if m := SCROLL.fullmatch(t):
            return call("scroll", direction=m["d"], amount=15 if m["far"] else 6)
        if m := SEARCH.fullmatch(t):
            return call("web_search", query=m["q"])
        if m := SITE.fullmatch(t):
            return call("open", target=f"https://{m['s'].replace(' ', '')}.{m['t']}")
        return None

    def target(self, t: str) -> Call | None:
        m = TARGET.fullmatch(t)
        if not m:
            return None
        name = m["t"]
        if name in ("settings", "windows settings"):
            return call("open", target="settings")
        if name.endswith((" settings", " setting")) and name.rsplit(" ", 1)[0].replace("blue tooth", "bluetooth") in SETTINGS:
            return call("open", target=name.rsplit(" ", 1)[0].replace("blue tooth", "bluetooth") + " settings")
        if re.sub(r" folder$", "", name) in FOLDERS:
            return call("open", target=re.sub(r" folder$", "", name))
        if (f := FILES.fullmatch(t)) and (g := self.catalog.resolve(f["g"], "game")):
            return call("open_game_files", game=g.name)
        if e := self.catalog.resolve(name):
            return call("open", target=e.name)
        name = re.sub(r" (?:tab|page|button|section|menu)$", "", name)
        return self.control(name)       # "go to library" inside an app that is already open
