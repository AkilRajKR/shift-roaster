from shiftsync.__main__ import main
from shiftsync.services.selftest import run


def test_self_test_passes_every_step():
    lines: list[str] = []
    assert run(echo=lines.append) == 0
    assert lines[-1] == "Self-test passed." and sum("[PASS]" in x for x in lines) == 6
    assert any("constraint solver" in x for x in lines)


def test_self_test_flag_runs_without_a_window(capsys):
    assert main(["ShiftFlow", "--self-test"]) == 0
    assert "Self-test passed." in capsys.readouterr().out
