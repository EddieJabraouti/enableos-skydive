# EnableOS Skydive

A voice control bar for Windows. Say what you want and it happens; it only talks back when you ask
a question or it needs a decision.

Double-click `EnableOS.cmd`, click **Talk**, and speak. It keeps listening until you click **Stop**.

Simple commands need no API key. For everything else, set `OPENAI_API_KEY` first. To see actions and
timings, run `uv run python -m enableos -v` instead.

The first run downloads three small models (81 MB) to `%LOCALAPPDATA%\EnableOS\models`.

| Control | Effect |
| --- | --- |
| Talk / Stop, or Ctrl+Alt+Space | Start or stop listening |
| ✕ | Quit |
| Esc twice, or say "stop" | Drop everything in progress |
| `uv run python -m enableos --plan "open brave"` | Show the local plan without running it |

## How it works

```
mic -> voice detection -> streaming recogniser -> decider --understood--> action
  \                        (on this PC)              |
   \-- audio, while you are still talking --> Realtime model <--the rest--/
                                                |      ^
                                         tool calls   controls on screen, as text
```

**Local lane** (`ears.py`, `reflex.py`, `semantic.py`). Speech is recognised on the CPU as it arrives, then
understood in three layers, strictest first:

1. *Fixed phrasings*: volume, theme, media, tabs, copy and paste.
2. *Action + object*: a verb plus something that exists right now, such as an installed app, an open window or a
   control on screen. "Close Discord" and "click Library" need no rule of their own.
3. *Meaning*: a small sentence model matches the request to example phrases in `intents.py`, so "it's way too
   loud" works. To teach it a phrasing, add a line there. On 60 phrases it had never seen, it got 22 of 30
   commands right, 1 wrong and left 7 alone, and acted on 1 of 30 ordinary remarks.

- A clause runs as soon as the next one starts: in "go to Steam **and** open...", Steam opens mid-sentence.
- A complete command ends after 200 ms of silence. An unfinished one ("open the...") gets up to 1.2 s.
- Negations and corrections are never handled locally.

**Model lane** (`brain.py`). `gpt-realtime-2.1-mini` over one open socket, with audio in and text or tool
calls out. Each call runs as soon as it arrives, and a request marked finished gets no extra round trip.

It is one continuing conversation, not a fresh model per command: instructions are sent once, and
"now close it" can refer to the last thing done. Stop and Talk keep the same session. The API ends a session
after 60 minutes; the app reconnects and passes on a short recap. Quitting forgets everything.

Status: tested against a scripted stand-in server, not yet against the live API.

**Screen as text** (`screen.py`, `ocr.py`). The model gets a finished description, not a picture to interpret:

```
Active window: Inbox - Mail (outlook.exe)
Since your last step: new: button "Send"; now: edit "To" (focused, contains "Dana")
Named by the user, probably: [7]
[6] edit "To" (focused, contains "Dana")
  Lunch moved to Friday
[7] button "Reply"
```

- Controls come from Windows UI Automation, in reading order, with focus, ticks and field contents.
- After each step the code waits for the screen to change (up to about 0.7 s) and says what changed.
- Names the user spoke are matched to items in advance. This is a hint; the model still decides.
- Apps that hide their controls (Steam, many games) are read with the text recognition built into Windows.
- Screenshots are only sent when the model asks. They show the monitor with the active window.
- Limits: 200 controls and 6,000 characters of text per screen; the model is told how much was cut. Icons
  without a name are invisible to it. A step marked final is not checked afterwards.

**Hands** (`screen.py`, `ghost.py`). Controls are pressed through Windows automation, not by moving the mouse, so
yours stays free. The blue cursor on screen only illustrates what the agent is pressing. Two exceptions borrow the
real mouse for about 30 ms and put it back: text read off the pixels (Steam, games) and controls that offer no
other way in. Typing still goes to the focused window. Apps running as administrator cannot be controlled unless
EnableOS is started as administrator too.

**Confirmations** (`actions.py`). Decided in code, not by the model: PowerShell commands, risky buttons
(send, delete, buy...), delete keys, and Enter in chat, mail and terminal windows. Silence means no.
This is a word list, so an icon with no name or an unusual label can get past it.

## What leaves this PC

Only while listening, and only with an API key set:

- While Talk is on, audio of **any** detected speech, not just commands, is streamed to OpenAI as you talk. If the local lane handles the command, the
  audio is cleared before the model answers it, and a one-line text summary is sent to keep the conversation coherent.
- For model requests: the active window's title, its controls, **the visible text and field contents**
  (never password fields), other window titles, and a screenshot if the model asks for one.

Answers to confirmations stay local. Without a key, nothing is sent.

## From EnableOS-MVP

Kept as ideas and rewritten: the rule-based router (now the decider), risk tiers (now confirmations),
latency tracing (now shown on the bar) and the overlay's look. Dropped: FastAPI, Electron, Supabase, memory,
planner, MCP, wake word, eye and head tracking. The MVP's Windows provider was stubs, so that layer is new.

## Tests

`uv run pytest`. No network, microphone or desktop input is used.

Sentence model: [all-MiniLM-L6-v2](https://huggingface.co/Xenova/all-MiniLM-L6-v2) (Apache 2.0).
Recogniser: [Kroko ASR](https://huggingface.co/Banafo/Kroko-ASR); check its licence before redistributing it.
