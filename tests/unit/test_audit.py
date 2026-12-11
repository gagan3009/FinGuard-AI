import json
import subprocess
import sys
import threading

import pytest

from finguard.adapters.local.audit import (
    GENESIS_HASH,
    HashChainAuditSink,
    _exclusive,
    event_hash,
)
from finguard.domain.models import Principal, PrincipalKind, Role
from finguard.errors import AuditError

ACTOR = Principal(
    principal_id="analyst-1", display_name="A", kind=PrincipalKind.HUMAN, roles=[Role.ANALYST]
)

WRITER = """
import sys
from pathlib import Path

from finguard.adapters.local.audit import HashChainAuditSink
from finguard.domain.models import Principal, PrincipalKind, Role

actor = Principal(
    principal_id=sys.argv[2], display_name="W", kind=PrincipalKind.HUMAN, roles=[Role.ANALYST]
)
sink = HashChainAuditSink(Path(sys.argv[1]))
for i in range(int(sys.argv[3])):
    sink.append(actor, f"step.{i}")
"""


@pytest.fixture
def log(tmp_path):
    path = tmp_path / "audit.jsonl"
    sink = HashChainAuditSink(path)
    for i in range(3):
        sink.append(ACTOR, f"step.{i}", case_id="CASE-1", payload={"i": i, "note": "original"})
    return path


def rewrite_lines(path, edit):
    lines = path.read_text(encoding="utf-8").splitlines()
    path.write_text("\n".join(edit(lines)) + "\n", encoding="utf-8")


def test_given_edited_payload_when_verified_then_tampering_is_detected_at_that_event(log):
    # Arrange
    def edit(lines):
        event = json.loads(lines[1])
        event["payload"]["note"] = "forged"
        lines[1] = json.dumps(event)
        return lines

    rewrite_lines(log, edit)

    # Act
    result = HashChainAuditSink(log).verify()

    # Assert
    assert not result.valid
    assert result.first_bad_seq == 2


def test_given_deleted_middle_event_when_verified_then_gap_is_detected(log):
    # Arrange
    rewrite_lines(log, lambda lines: [lines[0], lines[2]])

    # Act
    result = HashChainAuditSink(log).verify()

    # Assert
    assert not result.valid


def test_given_reordered_events_when_verified_then_it_is_detected(log):
    # Arrange
    rewrite_lines(log, lambda lines: [lines[1], lines[0], lines[2]])

    # Act
    result = HashChainAuditSink(log).verify()

    # Assert
    assert not result.valid


def test_given_recomputed_hash_but_broken_link_when_verified_then_it_is_detected(log):
    # Arrange
    def edit(lines):
        event = json.loads(lines[2])
        event["prev_hash"] = "0" * 64
        lines[2] = json.dumps(event)
        return lines

    rewrite_lines(log, edit)

    # Act
    result = HashChainAuditSink(log).verify()

    # Assert
    assert not result.valid
    assert result.detail == "previous-hash link is broken"


def test_given_persisted_log_when_reopened_then_chain_continues_and_stays_valid(log):
    # Arrange
    reopened = HashChainAuditSink(log)

    # Act
    event = reopened.append(ACTOR, "step.3")

    # Assert
    assert event.seq == 4
    assert HashChainAuditSink(log).verify().valid


def test_given_untouched_log_when_verified_then_head_hash_is_reported(log):
    # Act
    sink = HashChainAuditSink(log)

    # Assert
    assert sink.verify().head_hash == sink.head_hash()


def test_given_log_edited_while_sink_is_live_when_verified_then_tampering_is_detected(log):
    # Arrange
    live = HashChainAuditSink(log)

    def edit(lines):
        event = json.loads(lines[1])
        event["payload"]["note"] = "forged"
        lines[1] = json.dumps(event)
        return lines

    rewrite_lines(log, edit)

    # Act
    result = live.verify()

    # Assert
    assert not result.valid
    assert result.first_bad_seq == 2


def test_given_newest_event_removed_while_sink_is_live_when_verified_then_it_is_detected(log):
    # Arrange
    live = HashChainAuditSink(log)
    rewrite_lines(log, lambda lines: lines[:-1])

    # Act
    result = live.verify()

    # Assert
    assert not result.valid
    assert "differs" in result.detail


def test_given_failed_write_when_appending_then_no_phantom_event_remains(log, monkeypatch):
    # Arrange
    sink = HashChainAuditSink(log)

    def broken_write(self, handle, line):
        raise OSError("disk full")

    # Act
    with monkeypatch.context() as patch:
        patch.setattr(HashChainAuditSink, "_write_line", broken_write)
        with pytest.raises(AuditError):
            sink.append(ACTOR, "step.3")

    # Assert
    assert len(sink.events()) == 3
    assert sink.append(ACTOR, "step.3").seq == 4
    assert HashChainAuditSink(log).verify().valid


def test_given_two_sinks_on_one_file_when_both_append_then_the_chain_does_not_fork(tmp_path):
    # Arrange
    path = tmp_path / "audit.jsonl"
    first, second = HashChainAuditSink(path), HashChainAuditSink(path)

    # Act
    first.append(ACTOR, "a.1")
    second.append(ACTOR, "b.1")
    first.append(ACTOR, "a.2")

    # Assert
    assert [event.action for event in second.events()] == ["a.1", "b.1", "a.2"]
    assert first.verify().valid
    assert second.verify().valid
    assert HashChainAuditSink(path).verify().valid


def test_given_threads_appending_when_verified_then_sequence_is_contiguous(tmp_path):
    # Arrange
    path = tmp_path / "audit.jsonl"
    sink = HashChainAuditSink(path)

    def worker(n):
        for i in range(10):
            sink.append(ACTOR, f"t{n}.{i}")

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(4)]

    # Act
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    # Assert
    assert [event.seq for event in sink.events()] == list(range(1, 41))
    assert HashChainAuditSink(path).verify().valid


def test_given_processes_appending_concurrently_when_verified_then_one_chain_results(tmp_path):
    # Arrange
    path = tmp_path / "audit.jsonl"
    writers = [
        subprocess.Popen(  # noqa: S603  (fixed interpreter and script, no untrusted input)
            [sys.executable, "-c", WRITER, str(path), f"writer-{n}", "10"]
        )
        for n in range(3)
    ]

    # Act
    codes = [writer.wait(timeout=120) for writer in writers]

    # Assert
    assert codes == [0, 0, 0]
    result = HashChainAuditSink(path).verify()
    assert result.valid
    assert result.events_checked == 30


def test_given_torn_final_record_when_verified_then_log_is_invalid_and_appends_are_refused(log):
    # Arrange
    with log.open("ab") as handle:
        handle.write(b'{"seq": 4, "ts"')
    sink = HashChainAuditSink(log)

    # Act
    result = sink.verify()

    # Assert
    assert not result.valid
    assert result.detail == "unterminated final record"
    with pytest.raises(AuditError):
        sink.append(ACTOR, "step.3")


def test_given_unreadable_record_when_appending_then_the_sink_refuses(log):
    # Arrange
    with log.open("ab") as handle:
        handle.write(b"not json\n")
    sink = HashChainAuditSink(log)

    # Act
    with pytest.raises(AuditError):
        sink.append(ACTOR, "step.3")

    # Assert
    assert not sink.verify().valid


def test_given_appended_events_when_hashed_with_public_helper_then_it_matches_the_chain(log):
    # Act
    events = HashChainAuditSink(log).events()

    # Assert
    assert events[0].prev_hash == GENESIS_HASH
    assert all(event_hash(event) == event.hash for event in events)


def test_given_lock_held_elsewhere_when_waiting_then_it_times_out_with_an_audit_error(tmp_path):
    # Arrange
    path = tmp_path / "audit.jsonl"
    path.write_bytes(b"")

    # Act / Assert
    with (
        path.open("a+b") as holder,
        path.open("a+b") as waiter,
        _exclusive(holder),
        pytest.raises(AuditError),
        _exclusive(waiter, timeout=0.1),
    ):
        pass
