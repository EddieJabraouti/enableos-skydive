"""The last local layer: matches meaning instead of wording, with a 23 MB sentence model on the CPU.

It compares what was said with the example phrases in intents.py (about a millisecond) and acts only on
a close match that clearly beats every other reading, including "not a command at all".
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np

from .intents import APP, INTENTS, NONE
from .reflex import Call, call

CLOSE, CLEAR = 0.65, 0.03       # minimum similarity, and minimum lead over the runner-up
# "Too loud" and "too quiet" sit close together in meaning space, and picking wrong does the reverse of what was
# asked. So meaning picks the topic and wording picks the direction; without a cue, opposites need a clear lead.
OPPOSITE = 0.10
_TOO = r"\b(?:too|so|super|way|really|very|awfully) (?:\w+ )?"
CUES = [(("change", -15), rf"{_TOO}(?:loud|noisy)|\b(?:noisy|blasting|deafening|quieter|softer|lower|down|reduce|my ears)\b"),
        (("change", 15), rf"{_TOO}(?:quiet|soft|low|faint)|\b(?:faint|louder|stronger|up|more|boost|raise)\b|"
                         r"\b(?:can't|cannot|can hardly|can barely) hear\b"),
        (("mute", True), r"\b(?:off|silence|silent|cut|kill|mute|no sound)\b"),
        (("mute", False), r"\b(?:back|again|unmute|on)\b"),
        (("mode", "dark"), rf"{_TOO}(?:bright|white)|\b(?:blinding|burning|glare|darker|night|black|go dark)\b"),
        (("mode", "light"), rf"{_TOO}(?:dark|dim)|\b(?:brighter|lighter|bright again|light colou?rs)\b")]
CUES = [(setting, re.compile(rx)) for setting, rx in CUES]
# Questions about a thing, and stories about people, are not requests to do it.
TALK = re.compile(r"^(?:how|what|what's|why|who|when|which|did|does|do|was|were|are|is)\b|"
                  r"\b(?:he|she|they|him|her|his|their|yesterday|last (?:night|week|time)|remind|tell|send|post|message|"
                  r"install|uninstall|delete|remove|buy|shut down the (?:computer|pc)|restart)\b")
ALLOWED = re.compile(r"^(?:is|does) (?:my )?(?:windows|computer|pc)\b.*\bupdate")


def _opposed(a: Call, b: Call) -> bool:
    """Same tool, same kind of setting, different value: dark/light, up/down, mute/unmute."""
    return a.tool == b.tool and a.tool in ("set_theme", "set_volume") and set(a.kwargs) == set(b.kwargs)


class Semantic:
    def __init__(self, folder: Path):
        import onnxruntime as ort
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 2
        self.net = ort.InferenceSession(str(folder / "model.onnx"), opts)
        self.vocab = json.loads((folder / "tokenizer.json").read_text("utf-8"))["model"]["vocab"]
        pairs = [(i, p) for i, (_, ps) in enumerate(INTENTS) for p in ps] + [(-1, p) for p in NONE]
        self.label = np.array([i for i, _ in pairs])
        self.examples = np.vstack([self._embed(p) for _, p in pairs])

    def classify(self, text: str, app: str | None = None) -> Call | None:
        """`app` is the name of an app that `text` mentions as "the app"."""
        if len(text.split()) > 12 or (TALK.search(text) and not ALLOWED.search(text)):
            return None
        near = self.examples @ self._embed(text)
        best = int(near.argmax())
        i = self.label[best]
        if i < 0 or near[best] < CLOSE or near[best] - near[~self._same_topic(i)].max() < CLEAR:
            return None
        c = INTENTS[i][0]
        against = [j for j, (o, _) in enumerate(INTENTS) if j != i and _opposed(c, o)]
        if against:
            cued = [s for s, rx in CUES if s[0] in c.kwargs and rx.search(text)]
            if len(cued) == 1:
                c = call(c.tool, **dict(cued))
            elif near[best] - near[np.isin(self.label, against)].max() < OPPOSITE:
                return None
        if APP not in c.kwargs.values():
            return c
        return call(c.tool, **{k: app if v is APP else v for k, v in c.kwargs.items()}) if app else None

    def _same_topic(self, i: int) -> np.ndarray:
        """Examples of this intent and of its opposites, which must not count as rivals."""
        c = INTENTS[i][0]
        return np.isin(self.label, [i, *(j for j, (o, _) in enumerate(INTENTS) if j != i and _opposed(c, o))])

    def _embed(self, text: str) -> np.ndarray:
        ids = np.array([self._tokens(text)], np.int64)
        out = self.net.run(None, {"input_ids": ids, "attention_mask": np.ones_like(ids),
                                  "token_type_ids": np.zeros_like(ids)})[0][0].mean(0)
        return out / np.linalg.norm(out)

    def _tokens(self, text: str) -> list[int]:
        """WordPiece for plain lowercase English, which is all the recogniser produces."""
        v, ids = self.vocab, []
        for word in re.findall(r"[a-z0-9]+|[^\sa-z0-9]", text.lower()):
            at, pieces = 0, []
            while at < len(word):
                pre = "##" if at else ""
                end = next((e for e in range(len(word), at, -1) if pre + word[at:e] in v), None)
                if end is None:
                    pieces = [v["[UNK]"]]
                    break
                pieces.append(v[pre + word[at:end]])
                at = end
            ids += pieces
        return [v["[CLS]"], *ids[:62], v["[SEP]"]]
