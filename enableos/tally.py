"""How well it is adapting: for each request who did it, how long it took and what it cost. Never what was said."""
from __future__ import annotations

import time
from statistics import median

SCHEMA = "create table if not exists did(at real, lane text, ms real, cost real, ok integer);"
FREE = ("local", "habit", "route")          # nothing left this PC
WEEK = 7 * 86400


class Tally:
    def __init__(self, db, lock):
        self.db, self.lock = db, lock
        db.executescript(SCHEMA)

    def add(self, lane: str, ms: float, cost: float, ok: bool, at: float | None = None) -> None:
        with self.lock:
            self.db.execute("insert into did values(?,?,?,?,?)", (at or time.time(), lane, ms, cost, int(ok)))
            self.db.commit()

    def forget(self) -> None:
        with self.lock:
            self.db.execute("delete from did")
            self.db.commit()

    def report(self, now: float | None = None) -> str:
        now = now or time.time()
        with self.lock:
            rows = self.db.execute("select at, lane, ms, cost, ok from did where at > ?", (now - 2 * WEEK,)).fetchall()
        week, before = [r for r in rows if r[0] > now - WEEK], [r for r in rows if r[0] <= now - WEEK]
        if not week:
            return "Nothing measured yet this week."
        free = lambda rs: sum(r[1] in FREE for r in rs)
        share = lambda rs: round(100 * free(rs) / len(rs))
        took = lambda rs: f"{median(r[2] for r in rs) / 1000:.1f} s"
        paid = [r for r in week if r[1] not in FREE]
        learned = [r for r in week if r[1] in ("habit", "route")]
        lines = [f"Last 7 days: {len(week)} requests, {share(week)}% done without AI" + (f" (the week before: {share(before)}%)." if before else ".")]
        if learned:
            lines.append(f"{len(learned)} used something learned from you, typically in {took(learned)}.")
        if paid:
            lines.append(f"{len(paid)} needed AI, typically {took(paid)} each, ${sum(r[3] for r in paid):.3f} in all.")
        if bad := sum(not r[4] for r in week):
            lines.append(f"{bad} did not work.")
        return "\n".join(lines)
