# EnableOS Skydive

A voice control bar for Windows. Say what you want and it happens; it only talks back when you ask
a question or it needs a decision.

Open `dist\EnableOS\EnableOS.exe` (build it once, below) or double-click `EnableOS.cmd`, then click **Talk**, and speak. It keeps listening until you click **Stop**.

Simple commands need no API key. For everything else, copy `.env.example` to `.env`, put your
OpenAI key in it and restart. That file is git-ignored and overrides any `OPENAI_API_KEY` set in Windows. To see actions and
timings, run `uv run python -m enableos -v` instead.

The first run downloads three small models (81 MB) to `%LOCALAPPDATA%\EnableOS\models`.

| Control | Effect |
| --- | --- |
| Talk / Stop, or Ctrl+Alt+Space | Start or stop listening |
| Microphone button | Mute: lets go of the microphone, while a running job carries on |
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

The dot shows a microphone when off, green that follows your voice when listening, a turning blue arc when working, and a tick when
something is done. It never shows a transcript. Drag it anywhere. Mute and learning sit beside it; hover for quit.

What was asked and done is written to `%LOCALAPPDATA%\EnableOS\log.txt`, on this PC only, so a wrong move can be traced.
Typed text is left out, it keeps half a megabyte at most, and "forget everything" deletes it.

The dot and the agent's cursor show up in screenshots, recordings and screen shares. They are left out only of the
captures the app takes for itself.

## Screenshots

The model normally gets text, and after the first look only what changed. When text is not enough it can ask for one
picture of the active window. Set `ENABLEOS_SCREENSHOTS` in `.env` to `allow` (default), `ask` or `never`.

## Tasks

"Play this", "go through all of these", "keep doing it until it's done": the request becomes a task that keeps going until
the goal is visibly reached, it gets stuck, or it hits a limit. Hover over the dot for the goal, step and cost.

- Say "stop", click Stop or press Esc twice to end it. "Keep going" resumes the last one.
- What you say meanwhile is sorted in under a second: help with the job steers it, a different request replaces it, and other talk is
  ignored. The job makes no move while that is decided.
- A task pauses at $0.50 (`ENABLEOS_TASK_BUDGET`), 400 steps or 30 minutes.
- Tasks are done by sight. Every turn, `ENABLEOS_TASK_MODEL` (default `gpt-6-luna`) gets a picture of the active window, its own
  notes and its last moves. It keeps one manual per app or website in `memory.db` and reuses it next time.
- The realtime model only listens, answers and picks direct actions (open, search a site, media, volume, windows). Everything that needs
  a click or typing, even one click, goes to the task model, which gets a picture plus the app's controls grouped by part of the app.
- It borrows your mouse for each click, and does not act if you have switched to another window.

## Showing it how

Say "watch me", do it, and talk it through if you like. Say "done" and it writes itself a lesson: the job, your rule or strategy,
the layout and the steps. Then "your turn", or any later task in that app, uses it.

- Up to 14 pictures of the active window, your clicks and what you said go to OpenAI when you say "done". Stop sends nothing.
- Which letters you type is never recorded, though typed text can be visible in the pictures. Private browser windows are skipped.
- Only the written lesson is kept, in `memory.db`.

## Learning from ordinary use

While EnableOS is open, even with Talk off, it notes how you use the PC and builds a graph from it. No model is involved and
nothing is sent. It pauses while you talk to it or while it works, and the button with three linked dots
is violet when it is on. Click it to pause.

- Nodes: apps and websites (a website counts as an app, whichever browser), the pages and folders you return to, and the names of
  buttons, tabs and menu items you press. Links: what usually follows what, inside an app and from one app to the next.
- Three uses make a habit. Then "open the usage page", "open voice settings in Discord" or "open my usual stuff" run locally,
  without a model. Meaning counts too: "pull up my api costs" finds the usage page.
- What it is less sure of is given to the model as a hint, limited to the app in use and to what matches the request.
- Never noted: what you type, list rows, links and page text, private windows, password managers, searches, and pages that look like
  sign-in, banking, payment, health or adult sites. That last check goes by words in the title and address, so it can miss some.
- Buttons are not noted in full-screen games. One-off items are deleted after 30 days.
- Say "stop learning" or "start learning"; the choice survives a restart. "Forget everything" deletes it all.

## Jobs it can repeat by itself

When the model finishes a job of up to six steps, the way is kept: what was pressed, by name, and what the screen showed at the end.
The next time you ask, it runs on this PC in well under a second, free, with no picture taken. This works the same in every app.

- Each step is looked up again by name, and the end is checked. If anything is missing or different, the model takes over, is told how
  far it got, and a way that keeps failing is deleted.
- If what you asked for is not named by what was pressed or where it ended, it has to work the same way twice before it is reused.
- Not kept: jobs with a step that needs your confirmation, jobs you corrected on the way, "the first one" or "this", text you did not
  say yourself, sensitive pages, and anything while learning is paused.
- Say "no, not that" within 30 seconds, or "forget that" within two minutes, to delete the way it just used.
- The model is also given up to three related ways as hints when it does have to work something out.

Say "show me my stats" for the last 7 days: requests done without AI, typical times and what the AI ones cost. Only these numbers
are stored, never what was said.

## Learning from you

When a request fails, do it yourself. EnableOS watches from the request until you pause for 12 seconds (longer while Roblox loads) or arrive, then
links what you said to what you did. Next time it runs those steps, however the phrase was transcribed.

- Destinations beat clicks: a Roblox game, web page, folder or app is reopened directly. Other steps are replayed by name.
- If what you did does not resemble what you said, it asks before saving. No answer means no.
- Say "forget that", "forget everything", or "what have you learned". Routines that fail twice stop being used.
- It never records which keys you press. It reads finished text from ordinary fields, never from password fields, and
  ignores private browser windows. Sign-in details are removed from web addresses.
- Everything is in `%LOCALAPPDATA%\EnableOS\memory.db`, unencrypted. `ENABLEOS_LEARN=off` in `.env` turns it off.

## Building the exe

```powershell
uv run pyinstaller packaging/EnableOS.spec --noconfirm
```

The result is the folder `dist\EnableOS` (about 230 MB). Keep `EnableOS.exe` together with `_internal`. It is not
code-signed, so Windows may warn about it on other PCs. `EnableOS.exe --check result.txt` tests a build.

## What leaves this PC

Only while listening, and only with an API key set:

- While Talk is on, audio of **any** detected speech, not just commands, is streamed to OpenAI as you talk. If the local lane handles the command, the
  audio is cleared before the model answers it, and a one-line text summary is sent to keep the conversation coherent.
- For model requests: the active window's title, its controls, **the visible text and field contents**
  (never password fields), other window titles, and a screenshot if the model asks for one.

- With learning on: names, page addresses and buttons from the graph, and earlier jobs, that match the request or the app in use.

Answers to confirmations stay local. Without a key, nothing is sent.

## From EnableOS-MVP

Kept as ideas and rewritten: the rule-based router (now the decider), risk tiers (now confirmations),
latency tracing (now shown on the bar) and the overlay's look. Dropped: FastAPI, Electron, Supabase, memory,
planner, MCP, wake word, eye and head tracking. The MVP's Windows provider was stubs, so that layer is new.

## Tests

`uv run pytest`. No network, microphone or desktop input is used.

Sentence model: [all-MiniLM-L6-v2](https://huggingface.co/Xenova/all-MiniLM-L6-v2) (Apache 2.0).
Recogniser: [Kroko ASR](https://huggingface.co/Banafo/Kroko-ASR); check its licence before redistributing it.
