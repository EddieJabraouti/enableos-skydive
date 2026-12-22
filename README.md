# EnableOS Skydive

A voice control bar for Windows. Say what you want and it happens; it only talks back when you ask
a question or it needs a decision.

Double-click `EnableOS.cmd`, click **Talk**, and speak. The microphone closes when you finish.

Simple commands need no API key. For everything else, set `OPENAI_API_KEY` first. To see actions and
timings, run `uv run python -m enableos -v` instead.

The first run downloads two speech models (58 MB) to `%LOCALAPPDATA%\EnableOS\models`.

| Control | Effect |
| --- | --- |
| Talk button | Listen for one request (click again to cancel) |
| Ctrl+Alt+Space | Keep listening until pressed again |
| ✕ | Quit |
| Esc twice, or say "stop" | Drop everything in progress |
| Move the mouse while it is moving the cursor | You take over |
| `uv run python -m enableos --plan "open brave"` | Show the local plan without running it |

## How it works

```
mic -> voice detection -> streaming recogniser -> decider --understood--> action
  \                        (on this PC)              |
   \-- audio, while you are still talking --> Realtime model <--the rest--/
                                                |      ^
                                         tool calls   controls on screen, as text
```

**Local lane** (`ears.py`, `reflex.py`, `catalog.py`). Speech is recognised on the CPU as it arrives.
The decider matches it against installed apps, Steam games, settings pages and a small grammar.

- A clause runs as soon as the next one starts: in "go to Steam **and** open...", Steam opens mid-sentence.
- A complete command ends after 200 ms of silence. An unfinished one ("open the...") gets up to 1.2 s.
- It acts only on clauses it fully understands. Negations and corrections always go to the model.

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

**Confirmations** (`actions.py`). Decided in code, not by the model: PowerShell commands, risky buttons
(send, delete, buy...), delete keys, and Enter in chat, mail and terminal windows. Silence means no.
This is a word list, so an icon with no name or an unusual label can get past it.

## What leaves this PC

Only while listening, and only with an API key set:

- Audio of detected speech is streamed to OpenAI as you talk. If the local lane handles the command, the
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

Recogniser: [Kroko ASR](https://huggingface.co/Banafo/Kroko-ASR); check its licence before redistributing it.
