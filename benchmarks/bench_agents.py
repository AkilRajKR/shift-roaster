"""Timing of the task agents and the assistant at 1,000 and 10,000 employees (v3.3).
Run:  python benchmarks/bench_agents.py [1000 10000]   - prints a markdown table. Offline, single process."""
from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from shiftsync.domain.employee import Employee  # noqa: E402
from shiftsync.domain.policies import CoverageTable, RotationHistory  # noqa: E402
from shiftsync.excel.reader import ImportResult  # noqa: E402
from shiftsync.services import agents  # noqa: E402
from shiftsync.services.assistant import Assistant  # noqa: E402
from shiftsync.services.generate import generate_roster  # noqa: E402
from shiftsync.services.history_store import HistoryStore  # noqa: E402
from shiftsync.services.session import Session, default_policy  # noqa: E402


def make_session(path: Path, n: int) -> Session:
    """n employees in teams of 10 over 5 locations. No head-count targets: with targets the solver searches for the best
    balance and generation takes minutes at this size, which is the solver's cost and not the agents' (docs/BENCHMARKS.md)."""
    teams = max(1, n // 10)
    emps = [Employee(f"E{t:04d}{i:02d}", f"N{t}-{i}", f"Team{t}", f"Loc{t % 5}") for t in range(teams) for i in range(n // teams)]
    cov = CoverageTable()
    s = Session(store=HistoryStore(path / "hist"))
    s.imported = ImportResult(emps, [], cov, RotationHistory(), None, False, {}, "x", "people.xlsx")
    s.set_month(2026, 12)
    s.policy = default_policy()
    return s


def generate(s: Session):
    res = generate_roster(s.build_request())
    assert res.ok, res.status
    s.attach_result(res)
    return res


def t(fn):
    t0 = time.perf_counter()
    out = fn()
    return time.perf_counter() - t0, out


def run(total: int) -> dict[str, float]:
    s = make_session(Path(tempfile.mkdtemp()), total)
    gen, _ = t(lambda: generate(s))
    emps = s.roster.employees
    step = max(1, len(emps) // 200)
    lines = "\n".join(f"{e.employee_id} 8-9 Dec" for e in emps[::step])
    parse_t, p = t(lambda: agents.parse_leave_requests(lines, emps, 2026, 12))
    pre_cold, _ = t(lambda: agents.preflight(s))
    pre_warm, _ = t(lambda: agents.preflight(s))
    bot = Assistant(s)
    s._cache.clear()  # first question of a session: nothing cached yet
    chat_cold, _ = t(lambda: bot.reply("who is on leave"))
    chat_warm, _ = t(lambda: [bot.reply(q) for q in ("coverage", "how many hours", "who has no shift", "which shifts are short")])
    one = agents.parse_leave_requests(f"{emps[0].employee_id} 8-9 Dec", emps, 2026, 12)
    leave_one, res = t(lambda: agents.apply_leave_requests(s, one))
    leave_batch, res2 = t(lambda: agents.apply_leave_requests(s, p))
    return {"employees": len(emps), "generate": gen, "parse_200_lines": parse_t, "requests": len(p.requests),
            "preflight_cold": pre_cold, "preflight_warm": pre_warm, "chat_cold": chat_cold, "chat_warm_each": chat_warm / 4,
            "leave_1_person": leave_one, "leave_ok_1": res.ok, "leave_batch": leave_batch, "leave_ok_batch": res2.ok}


if __name__ == "__main__":
    sizes = [int(a) for a in sys.argv[1:]] or [1000, 10000]
    rows = [run(n) for n in sizes]
    keys = list(rows[0])
    print("| metric | " + " | ".join(f"{r['employees']:,} employees" for r in rows) + " |")
    print("|---|" + "---|" * len(rows))
    for k in keys[1:]:
        print(f"| {k} | " + " | ".join((f"{r[k]:.3f} s" if isinstance(r[k], float) else str(r[k])) for r in rows) + " |")
