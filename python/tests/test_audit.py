import asyncio

import pytest

from shopfloor_mcp.audit import AuditError, AuditLog, verify


def test_chain_survives_a_restart(tmp_path):
    path = tmp_path / "log.jsonl"
    AuditLog(path, "opcua").write(event="call", tool="a")
    AuditLog(path, "opcua").write(event="call", tool="b")
    assert verify(path) == 2


@pytest.mark.parametrize("change", [lambda ls: [ls[0].replace("tool-0", "tool-X"), *ls[1:]], lambda ls: [ls[0], ls[2]]])
def test_editing_or_removing_a_line_is_found_at_the_next_line(tmp_path, change):
    path = tmp_path / "log.jsonl"
    log = AuditLog(path, "opcua")
    for n in range(3):
        log.write(event="call", tool=f"tool-{n}")
    path.write_text("\n".join(change(path.read_text(encoding="utf-8").splitlines())) + "\n", encoding="utf-8")
    with pytest.raises(AuditError, match="broken at line 2"):
        verify(path)


def test_no_log_line_means_no_data(tmp_path):
    log = AuditLog(tmp_path / "log.jsonl", "opcua")
    log.path = tmp_path  # a folder cannot be opened for writing
    asked = []

    async def read_machine():
        asked.append(True)

    with pytest.raises(AuditError, match="refused"):
        asyncio.run(log.call("opcua_read_signals", {}, read_machine))
    assert not asked


def test_a_failed_call_is_logged_with_its_reason(tmp_path):
    log = AuditLog(tmp_path / "log.jsonl", "opcua")

    async def fail():
        raise ValueError("sensor offline")

    with pytest.raises(ValueError):
        asyncio.run(log.call("opcua_read_signals", {"names": ["x"]}, fail))
    assert '"error":"sensor offline"' in log.path.read_text(encoding="utf-8")
    assert verify(log.path) == 2
