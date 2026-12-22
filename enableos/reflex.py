"""The decider: turns a transcript into actions in well under a millisecond, with no model.

It only claims a clause it understands completely. Anything else is left in `rest` for the
realtime model, so a miss costs latency and never a wrong action. Everything it can do is
reversible; risky work always takes the model lane, where confirmations live.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .catalog import FOLDERS, SETTINGS, Catalog, words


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
    (r"(?:pause|resume|play)(?: (?:the |my )?(?:music|song|video|track))?", "play_pause"),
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
    def __init__(self, catalog: Catalog):
        self.catalog = catalog
        self.names = [" ".join(words(e.name)) for e in catalog.entries]

    def parse(self, text: str) -> Plan:
        t = clean(text)
        if RETHINK.search(t):
            return Plan(rest=text.strip())
        plan = Plan()
        while t:
            t = TAIL.sub("", FILLER.sub("", t + " ").strip())
            if not t:
                break
            # Longest reading first, so a name containing "and" beats splitting on it.
            cuts = [(len(t), len(t))] + [m.span() for m in reversed(list(SEPARATOR.finditer(t)))]
            for end, nxt in cuts:
                hit = self.clause(TAIL.sub("", t[:end]))
                if hit:
                    plan.calls.append(hit)
                    t = t[nxt:]
                    break
            else:
                plan.rest = t
                break
        return plan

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
        return self.target(t)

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
        return None
