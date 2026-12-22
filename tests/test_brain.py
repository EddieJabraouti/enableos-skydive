"""The model lane against a scripted stand-in for the Realtime socket."""
import asyncio
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
import websockets

from enableos.brain import Brain
from enableos.screen import Element, Snapshot

SCR = Snapshot("scr")


class Server:
    def __init__(self):
        self.got, self.script, self.n, self.connections, self.rid = [], [], 0, 0, None
        up = threading.Event()

        async def main():
            async with websockets.serve(self.handle, "127.0.0.1", 0) as s:
                self.port = s.sockets[0].getsockname()[1]
                up.set()
                await asyncio.Future()
        threading.Thread(target=lambda: asyncio.run(main()), daemon=True).start()
        assert up.wait(5)

    async def handle(self, ws):
        self.connections += 1
        send = lambda **e: ws.send(json.dumps(e))
        async for raw in ws:
            e = json.loads(raw)
            self.got.append(e)
            if e["type"] == "session.update":
                await send(type="session.updated")
            elif e["type"] == "response.cancel":
                await send(type="response.done", response={"id": self.rid, "status": "cancelled"})
            elif e["type"] == "response.create":
                self.n += 1
                self.rid = rid = f"r{self.n}"
                step = self.script.pop(0) if self.script else []
                if step == ["badkey"]:
                    await send(type="error", error={"code": "invalid_api_key", "message": "sk-secret"})
                    return
                await send(type="response.created", response={"id": rid})
                for i, x in enumerate(step):
                    if x == "hang":
                        break
                    if isinstance(x, str):
                        await send(type="response.output_text.done", text=x)
                    else:
                        await send(type="response.output_item.done", response_id=rid, item={
                            "type": "function_call", "call_id": f"{rid}c{i}", "name": x[0],
                            "arguments": json.dumps(x[1])})
                else:
                    await send(type="response.done", response={"id": rid, "status": "completed"})

    def types(self):
        return [e["type"] for e in self.got]

    def outputs(self):
        return [e["item"]["call_id"] for e in self.got if e.get("item", {}).get("type") == "function_call_output"]


def wait(cond, s=3):
    end = time.time() + s
    while time.time() < end:
        if cond():
            return
        time.sleep(0.01)
    raise AssertionError("timed out")


@pytest.fixture
def rig():
    s, pool = Server(), ThreadPoolExecutor(1)
    s.calls, s.texts, s.states, s.looks, s.result = [], [], [], 0, lambda t, a: "ok"

    def execute(t, a):
        s.calls.append(t)
        return pool.submit(s.result, t, a)

    def observe():
        s.looks += 1
        return Snapshot("after", hwnd=s.looks), None
    b = Brain("k", "m", execute, observe, s.texts.append, s.states.append)
    b.url = f"ws://127.0.0.1:{s.port}"
    b.connect()
    wait(lambda: "ready" in s.states)
    yield b, s
    b.close()


def test_final_call_needs_no_second_response(rig):
    b, s = rig
    s.script = [[("set_theme", {"mode": "dark", "final": True})]]
    b.ask([], SCR)
    wait(s.outputs)
    time.sleep(0.2)
    assert s.calls == ["set_theme"] and s.n == 1 and s.texts == [] and s.looks == 0


def test_unfinished_call_gets_a_fresh_screen_and_only_one_is_kept(rig):
    b, s = rig
    s.script = [[("click", {"id": 1, "final": False})], [("click", {"id": 2, "final": True})]]
    b.ask(["opened Steam"], SCR)
    wait(lambda: len(s.outputs()) == 2)
    assert s.n == 2 and s.looks == 1 and s.types().count("conversation.item.delete") == 1
    assert any("<done>opened Steam</done>" in json.dumps(e) for e in s.got)


def test_failure_goes_back_even_when_marked_final(rig):
    b, s = rig
    s.result = lambda t, a: "error: no app"
    s.script = [[("open", {"final": True})], ["Which app do you mean?"]]
    b.ask([], SCR)
    wait(lambda: s.texts)
    assert s.n == 2


def test_decline_ends_the_turn(rig):
    b, s = rig
    s.result = lambda t, a: "error: the user declined"
    s.script = [[("run_powershell", {"final": False})]]
    b.ask([], SCR)
    wait(s.outputs)
    time.sleep(0.2)
    assert s.n == 1


def test_new_request_replaces_one_in_flight(rig):
    b, s = rig
    s.script = [["hang"], [("open", {"final": True})]]
    b.ask([], SCR)
    wait(lambda: b.active == "r1")
    b.ask([], SCR)
    wait(s.outputs)
    assert s.n == 2 and "response.cancel" in s.types() and s.calls == ["open"]


def test_back_to_back_requests_do_not_run_the_first(rig):
    b, s = rig
    s.script = [[("old", {"final": True})], [("new", {"final": True})]]
    b.ask([], SCR)
    b.ask([], SCR)
    wait(lambda: "new" in s.calls)
    assert s.calls == ["new"]


def test_every_call_is_answered_once_after_cancel(rig):
    b, s = rig
    gate = threading.Event()
    s.result = lambda t, a: gate.wait(2) and "ok"
    s.script = [[("click", {"final": False}), ("click", {"final": False})]]
    b.ask([], SCR)
    wait(lambda: len(s.calls) == 2)
    b.cancel()
    wait(lambda: len(s.outputs()) == 2)
    gate.set()
    time.sleep(0.2)
    assert s.n == 1 and len(s.outputs()) == 2


def test_bad_key_stops_retrying_and_is_not_shown(rig):
    b, s = rig
    s.script = [["badkey"]]
    b.ask([], SCR)
    wait(lambda: any(x.startswith("error") for x in s.states))
    time.sleep(1.4)
    assert s.connections == 1 and "sk-secret" not in "".join(s.states)


def test_words_spoken_while_connecting_are_kept(rig):
    _, s = rig
    b = Brain("k", "m", lambda t, a: None, lambda: (SCR, None), s.texts.append, s.states.append)
    b.url = f"ws://127.0.0.1:{s.port}"
    b.connect()
    b.audio(b"ab")
    b.ask([], SCR)
    wait(lambda: s.n == 1)
    t = s.types()[1:]           # after the fixture's own session.update
    assert t[0] == "session.update" and t.index("input_audio_buffer.append") < t.index("input_audio_buffer.commit")
    b.close()


def test_one_session_carries_many_requests(rig):
    b, s = rig
    for i in range(3):
        b.ask([], SCR)
        wait(lambda: s.n == i + 1 and b.active is None)
    assert s.connections == 1 and s.types().count("session.update") == 1


def test_a_dropped_session_reconnects_with_a_recap(rig):
    b, s = rig
    b.remember("user: open steam")
    b.loop.call_soon_threadsafe(lambda: b.loop.create_task(b.ws.close()))     # as the 60 minute limit does
    wait(lambda: s.connections == 2 and any("<earlier>" in json.dumps(e) for e in s.got))
    assert s.n == 0         # recalled, not acted on


def test_later_steps_send_only_what_changed(rig):
    b, s = rig
    rows = [Element("item", f"File {i}", (0, i, 9, i + 9)) for i in range(40)]
    one = Snapshot("Files", "f.exe", rows, body=[*range(40)], hwnd=5, epoch=1)
    two = Snapshot("Files", "f.exe", [*rows, Element("button", "Rename", (0, 0, 9, 9), id=77)], body=[*range(41)], hwnd=5, epoch=1)
    other = Snapshot("Mail", "m.exe", hwnd=6, epoch=2)
    for i, snap in enumerate((one, two, other)):
        b.ask([], snap)
        wait(lambda: s.n == i + 1 and b.active is None)
    sent = [e["item"]["content"][0]["text"] for e in s.got if e.get("item", {}).get("id", "").startswith("screen_")]
    assert sent[0].startswith("<screen>") and sent[2].startswith("<screen>")
    assert sent[1] == '<changes>\nnew, after [39]:\n[77] button "Rename"\n</changes>'
    assert s.types().count("conversation.item.delete") == 2        # the new window clears the screen and its update
