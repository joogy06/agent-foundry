"""usage_report.py + the memory_primer usage segment (design 2026-12-08 session telemetry).

Every test runs on a temporary HOME holding the synthetic transcripts under
fixtures/usage/ (no real transcript content). Time is injected (--now / now=).
"""
from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

META = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(META))

import memory_primer  # noqa: E402
import usage_report as ur  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "usage"
SENTINEL = "SENTINEL-7f3a-do-not-leak"
NOW = datetime(2026, 12, 8, 12, 0, 0, tzinfo=timezone.utc)
NOW_S = "2026-12-08T12:00:00+00:00"


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A temp HOME with ~/.claude/{projects,skills} copied from the fixtures."""
    claude = tmp_path / ".claude"
    shutil.copytree(FIXTURES / "projects", claude / "projects")
    shutil.copytree(FIXTURES / "skills", claude / "skills")
    ts = NOW.timestamp() - 3600
    for p in (claude / "projects").rglob("*"):
        if p.is_file():
            os.utime(p, (ts, ts))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    return claude


def _run(claude: Path, *args: str) -> subprocess.CompletedProcess:
    env = dict(os.environ, HOME=str(claude.parent), PYTHONUTF8="1")
    return subprocess.run([sys.executable, str(META / "usage_report.py"), "--now", NOW_S, *args],
                          capture_output=True, text=True, env=env, cwd=str(claude.parent),
                          timeout=60)


def _state(claude: Path) -> Path:
    return claude / "state" / "usage"


# ---------------------------------------------------------------- DW-1 exact totals


def test_dw1_refresh_then_json_exact_totals(home):
    r = _run(home, "--refresh")
    assert r.returncode == 0, r.stderr
    r = _run(home, "--all", "--json")
    assert r.returncode == 0, r.stderr
    rep = json.loads(r.stdout)
    assert rep["schema"] == "usage-report.v1"
    assert rep["window"] == {"from": "2026-12-01", "to": "2026-12-07"}
    # msg_A counted once (two copies in s1, one more in the resumed s2); msg_B spaced colon
    # counted; msg_C (2026-12-08) and msg_E (2026-11-30) outside; <synthetic> skipped.
    assert rep["main_tokens_by_model"] == {
        "claude-fable-5-2": {"input": 15, "output": 1500, "cache_creation": 100, "cache_read": 200},
        "claude-opus-5-5": {"input": 1, "output": 700, "cache_creation": 2, "cache_read": 3},
        "claude-sonnet-5-5": {"input": 0, "output": 50, "cache_creation": 0, "cache_read": 0},
    }
    assert rep["agent_tokens_by_model"] == {
        "claude-opus-5-5": {"input": 7, "output": 2000, "cache_creation": 0, "cache_read": 0},
        "claude-sonnet-5-5": {"input": 0, "output": 100, "cache_creation": 0, "cache_read": 0},
    }
    # Skill on the SECOND copy of msg_A is seen (every assistant line inspected), once only.
    assert rep["skills"] == {"forge": 1, "superpowers:brainstorming": 1, "wiki": 1}
    assert rep["agent_calls"] == {"bob (opus)": 1}
    assert rep["agents_run"] == {"bob (claude-opus-5-5)": 1}


def test_dw1_project_scope_defaults_to_cwd_slug(home):
    _run(home, "--refresh")
    rep = json.loads(_run(home, "--project=-proj-b", "--json").stdout)
    assert rep["main_tokens_by_model"] == {
        "claude-opus-5-5": {"input": 0, "output": 400, "cache_creation": 0, "cache_read": 0}}
    assert rep["skills"] == {"wiki": 1}
    # cwd = temp HOME, whose slug has no transcripts: an empty report, not an error.
    r = _run(home, "--json")
    assert r.returncode == 0
    assert json.loads(r.stdout)["scope"] == ur.project_slug(home.parent)


def test_dw1_summary_fields(home):
    _run(home, "--refresh")
    s = json.loads((_state(home) / "summary.json").read_text(encoding="utf-8"))
    assert s["schema"] == "usage-summary.v1"
    assert s["main_output_by_family"] == {"fable": 1500, "opus": 700, "sonnet": 50}
    assert s["agent_output_by_family"] == {"opus": 2000, "sonnet": 100}
    assert s["total_output"] == 4350
    assert s["fable_weekly_output"] == 1500
    assert s["fable_share"] == round(1500 / 4350, 4)
    assert s["agents"]["count"] == 1
    assert s["top_skills"] == ["forge", "superpowers:brainstorming", "wiki"]
    assert s["advice"] == []          # total below 100k
    assert s["fable_weekly_output_limit"] is None


# ---------------------------------------------------------------- DW-2 sentinel


def test_dw2_no_text_leaks_anywhere(home):
    outs = [_run(home, "--refresh"), _run(home, "--all"), _run(home, "--all", "--json"),
            _run(home, "--unused"), _run(home, "--unused", "--json")]
    for r in outs:
        assert r.returncode == 0, r.stderr
        assert SENTINEL not in r.stdout and SENTINEL not in r.stderr
    for name in ("cache.json", "summary.json"):
        assert SENTINEL not in (_state(home) / name).read_text(encoding="utf-8")


def test_dw2_non_identifier_names_are_masked():
    assert ur._safe_name("forge", "x") == "forge"
    assert ur._safe_name("a name with spaces " + SENTINEL, "x") == "other"
    assert ur._safe_name(None, "general-purpose") == "general-purpose"


# ---------------------------------------------------------------- DW-3 cache


def _count_opens(monkeypatch) -> list:
    opened = []
    real = ur._open_transcript

    def spy(path):
        opened.append(Path(path).name)
        return real(path)

    monkeypatch.setattr(ur, "_open_transcript", spy)
    return opened


def test_dw3_only_changed_files_reopened(home, monkeypatch):
    opened = _count_opens(monkeypatch)
    state = _state(home)
    ur.refresh(home, state, NOW)
    assert sorted(opened) == ["agent-x1.jsonl", "s1.jsonl", "s2.jsonl", "s3.jsonl"]
    opened.clear()
    ur.refresh(home, state, NOW)
    assert opened == []
    s3 = home / "projects" / "-proj-b" / "s3.jsonl"
    with open(s3, "a", encoding="utf-8") as fh:
        fh.write('{"type":"user","message":{"content":"x"}}\n')
    ts = NOW.timestamp() - 60
    os.utime(s3, (ts, ts))
    ur.refresh(home, state, NOW)
    assert opened == ["s3.jsonl"]


def test_dw3_corrupt_cache_rebuilt_and_deleted_file_dropped(home, monkeypatch):
    state = _state(home)
    state.mkdir(parents=True)
    (state / "cache.json").write_text("{corrupt", encoding="utf-8")
    ur.refresh(home, state, NOW)
    cache = json.loads((state / "cache.json").read_text(encoding="utf-8"))
    assert len(cache["files"]) == 4
    (home / "projects" / "-proj-b" / "s3.jsonl").unlink()
    ur.refresh(home, state, NOW)
    cache = json.loads((state / "cache.json").read_text(encoding="utf-8"))
    assert len(cache["files"]) == 3
    assert not any("proj-b" in k for k in cache["files"])


def test_dw3_files_written_only_after_completed_run(home, monkeypatch):
    state = _state(home)
    ur.refresh(home, state, NOW)
    before = {n: (state / n).read_bytes() for n in ("cache.json", "summary.json")}
    s1 = home / "projects" / "-proj-a" / "s1.jsonl"
    os.utime(s1, (NOW.timestamp() - 10, NOW.timestamp() - 10))

    def boom(*_a, **_k):
        raise RuntimeError("interrupted")

    monkeypatch.setattr(ur, "build_summary", boom)
    with pytest.raises(RuntimeError):
        ur.refresh(home, state, NOW)
    assert {n: (state / n).read_bytes() for n in before} == before
    assert sorted(p.name for p in state.iterdir()) == ["cache.json", "summary.json"]


def test_dw3_old_files_not_scanned(home):
    old = (NOW - timedelta(days=31)).timestamp()
    s3 = home / "projects" / "-proj-b" / "s3.jsonl"
    os.utime(s3, (old, old))
    assert str(s3) not in ur.discover(home, NOW)


# ---------------------------------------------------------------- DW-4 guard


@pytest.mark.parametrize("share,total,expect", [
    (0.41, 100_000, [ur.ADVICE_DELEGATE]),
    (0.40, 500_000, []),
    (0.90, 99_999, []),
])
def test_dw4_share_advice(share, total, expect):
    assert ur.guard_advice(share, total, 0, None) == expect


def test_dw4_weekly_limit():
    assert ur.guard_advice(0.1, 1_000_000, 300_000, None) == []
    assert ur.guard_advice(0.1, 1_000_000, 300_000, 400_000) == []
    assert ur.guard_advice(0.1, 1_000_000, 450_000, 400_000) == [
        "Fable output 450k over your limit 400k this week: consider /model opus for this session."]


def test_dw4_config_drives_summary_and_weekly_total_always_shown(home):
    state = _state(home)
    ur.refresh(home, state, NOW)
    s = json.loads((state / "summary.json").read_text(encoding="utf-8"))
    lines = ur.session_segment(state / "summary.json", None, NOW)
    assert "main 2k Fable" in lines[0]            # 1500 -> 2k, shown with no config
    assert s["advice"] == []
    (state / "config.json").write_text(json.dumps({"fable_weekly_output_limit": 1000}), encoding="utf-8")
    ur.refresh(home, state, NOW)
    s = json.loads((state / "summary.json").read_text(encoding="utf-8"))
    assert s["advice"] == [ur.ADVICE_WEEKLY.format(n=2, l=1)]   # share 34%: no delegate line


# ---------------------------------------------------------------- DW-5 segment


def _summary(path: Path, generated: datetime, advice=None) -> Path:
    path.write_text(json.dumps({
        "schema": "usage-summary.v1", "generated_at": generated.isoformat(),
        "window": {"from": "2026-12-01", "to": "2026-12-07"},
        "main_output_by_family": {"fable": 405_000, "opus": 593_000, "sonnet": 51_000},
        "agent_output_by_family": {"opus": 1_650_000, "sonnet": 5_000},
        "agents": {"count": 42, "by_type_model": {}}, "top_skills": ["forge", "wiki", "bob"],
        "fable_share": 0.15, "total_output": 2_700_000, "fable_weekly_output": 405_000,
        "fable_weekly_output_limit": None, "advice": advice or []}), encoding="utf-8")
    return path


def test_dw5_fresh_summary_line(tmp_path):
    p = _summary(tmp_path / "summary.json", NOW - timedelta(hours=2), advice=[ur.ADVICE_DELEGATE])
    lines = ur.session_segment(p, "claude-fable-5-2", NOW)
    assert lines[0] == ("📊 Usage 2026-12-01..2026-12-07 UTC, all projects (as of 2h ago): "
                        "main 405k Fable / 593k Opus / 51k Sonnet · agents 42 (1650k Opus, "
                        "5k Sonnet) · Fable share 15% · top skills forge, wiki, bob")
    assert lines[1:] == ["⚠  " + ur.ADVICE_DELEGATE, ur.RULE_FABLE]


@pytest.mark.parametrize("case", ["missing", "stale", "garbage", "wrongschema"])
def test_dw5_no_recent_data(tmp_path, case):
    p = tmp_path / "summary.json"
    if case == "stale":
        _summary(p, NOW - timedelta(hours=25), advice=[ur.ADVICE_DELEGATE])
    elif case == "garbage":
        p.write_text("{nope", encoding="utf-8")
    elif case == "wrongschema":
        p.write_text(json.dumps({"schema": "x"}), encoding="utf-8")
    lines = ur.session_segment(p, "claude-opus-5-5", NOW)
    assert lines == [ur.NO_DATA]
    lines = ur.session_segment(p, None, NOW)
    assert lines == [ur.NO_DATA, ur.RULE_UNKNOWN]      # no advice, rule still reaches Fable


def test_dw5_primer_reads_only_summary_and_survives_errors(tmp_path, monkeypatch):
    claude = tmp_path / ".claude"
    monkeypatch.setattr(memory_primer, "CLAUDE", claude)
    base = memory_primer.build_digest(cwd=tmp_path, payload={})
    head = base.splitlines()[:2]
    assert base.splitlines()[2:] == [ur.NO_DATA, ur.RULE_UNKNOWN]
    # Transcripts are never opened by the segment.
    monkeypatch.setattr(ur, "_open_transcript",
                        lambda p: (_ for _ in ()).throw(AssertionError("opened transcript")))
    (claude / "state" / "usage").mkdir(parents=True)
    _summary(claude / "state" / "usage" / "summary.json", datetime.now(timezone.utc))
    out = memory_primer.build_digest(cwd=tmp_path, payload={"model": "claude-fable-5-2"})
    assert out.splitlines()[:2] == head and out.splitlines()[-1] == ur.RULE_FABLE
    # An exception inside the segment leaves the memory and capability lines unchanged.
    monkeypatch.setattr(ur, "session_segment", lambda *a, **k: 1 / 0)
    assert memory_primer.build_digest(cwd=tmp_path, payload={}).splitlines() == head


def test_dw5_hook_exit_zero_with_broken_summary(home):
    state = _state(home)
    state.mkdir(parents=True)
    (state / "summary.json").write_text("\x00\x01 not json", encoding="utf-8")
    env = dict(os.environ, HOME=str(home.parent), PYTHONUTF8="1")
    r = subprocess.run([sys.executable, str(META / "memory_primer.py"), "--hook"],
                       input='{"session_id":"x","source":"startup"}', capture_output=True,
                       text=True, env=env, timeout=30)
    assert r.returncode == 0
    lines = r.stdout.splitlines()
    assert lines[0].startswith("🧠 Memory") and lines[1].startswith("🛠")
    assert lines[2:] == [ur.NO_DATA, ur.RULE_UNKNOWN]


# ---------------------------------------------------------------- DW-6 session model


@pytest.mark.parametrize("model,kind", [
    ("claude-fable-5-2", "fable"), ({"id": "claude-fable-5-2"}, "fable"),
    (None, "unknown"), ("", "unknown"), ("claude-opus-5-5", "other"),
    ({"display_name": "Sonnet 5.5"}, "other"),
])
def test_dw6_model_kind(model, kind):
    assert ur.model_kind(model) == kind


def test_dw6_rule_by_model(tmp_path):
    p = _summary(tmp_path / "summary.json", NOW - timedelta(minutes=5), advice=[ur.ADVICE_DELEGATE])
    fable = ur.session_segment(p, "claude-fable-5-2", NOW)
    unknown = ur.session_segment(p, None, NOW)
    other = ur.session_segment(p, "claude-opus-5-5", NOW)
    assert fable[-1] == ur.RULE_FABLE and len(fable) == 3
    assert unknown[-1] == ur.RULE_UNKNOWN and len(unknown) == 3
    assert len(other) == 1 and "as of 5m ago" in other[0]   # no rule, no advice


def test_dw6_payload_reader():
    assert memory_primer._read_hook_payload(io.StringIO('{"model":"m","source":"startup"}')) == {
        "model": "m", "source": "startup"}
    assert memory_primer._read_hook_payload(io.StringIO("")) == {}
    assert memory_primer._read_hook_payload(io.StringIO("[1]")) == {}
    assert memory_primer._read_hook_payload(io.StringIO("not json")) == {}


# ---------------------------------------------------------------- DW-7 unused + docs


def test_dw7_unused(home):
    _run(home, "--refresh")
    r = _run(home, "--unused", "--json")
    data = json.loads(r.stdout)
    # forge and wiki used; "superpowers:brainstorming" is a plugin skill, not the home one.
    assert data["unused"] == ["brainstorming", "idle"]
    assert "cleanupPeriodDays" in data["note"]
    text = _run(home, "--unused").stdout
    assert "idle" in text and "cleanupPeriodDays" in text


def test_dw7_report_without_cache_is_a_clean_message(home):
    r = _run(home, "--all")
    assert r.returncode == 1 and ur.NO_DATA in r.stderr


def test_dw7_crontab_line_documented():
    line = "17 * * * * python3 ~/.claude/skills/_meta/usage_report.py --refresh"
    assert line in (META / "usage_report.py").read_text(encoding="utf-8")
    r = subprocess.run([sys.executable, str(META / "usage_report.py"), "--help"],
                       capture_output=True, text=True, timeout=30)
    assert "--refresh" in r.stdout and "17 * * * *" in r.stdout


# ---------------------------------------------------------------- fix round 1 (review findings)


def test_fr1_item1_weekly_breach_alone_gives_only_the_model_line():
    weekly = ur.ADVICE_WEEKLY.format(n=10, l=5)
    assert ur.guard_advice(0.25, 40_000, 10_000, 5_000) == [weekly]
    assert ur.guard_advice(0.90, 40_000, 10_000, 5_000) == [weekly]          # total < 100k
    assert ur.guard_advice(0.41, 100_000, 10_000, 5_000) == [ur.ADVICE_DELEGATE, weekly]


def test_fr1_item2_payload_line_read_without_waiting_for_eof():
    import time
    r, w = os.pipe()
    os.write(w, b'{"model":"claude-fable-5-2","source":"startup"}\n')
    stream = os.fdopen(r, "r", encoding="utf-8")
    try:
        t0 = time.monotonic()
        got = memory_primer._read_hook_payload(stream)
        took = time.monotonic() - t0
    finally:
        os.close(w)           # EOF first, so a reader thread still blocked can finish
        time.sleep(0.05)
        stream.close()
    assert got.get("model") == "claude-fable-5-2"
    assert took < 0.5


def test_fr1_item2_still_capped_when_nothing_arrives():
    import time
    r, w = os.pipe()
    stream = os.fdopen(r, "r", encoding="utf-8")
    try:
        t0 = time.monotonic()
        assert memory_primer._read_hook_payload(stream, timeout=0.3) == {}
        assert time.monotonic() - t0 < 1.0
    finally:
        os.close(w)
        time.sleep(0.05)
        stream.close()


def test_fr1_item3_trailing_newline_name_rejected():
    assert ur._safe_name("PRIVATE_NOTE\n", "x") == "other"


def _fresh(tmp_path, **over) -> Path:
    p = _summary(tmp_path / "summary.json", NOW - timedelta(minutes=5))
    s = json.loads(p.read_text(encoding="utf-8"))
    s.update(over)
    p.write_text(json.dumps(s), encoding="utf-8")
    return p


@pytest.mark.parametrize("over", [{"advice": "Delegate"}, {"top_skills": "forge"},
                                  {"advice": [1, 2]}, {"top_skills": [None]}])
def test_fr1_item4_list_fields_must_be_lists_of_strings(tmp_path, over):
    assert ur.session_segment(_fresh(tmp_path, **over), "claude-opus-5-5", NOW) == [ur.NO_DATA]


def test_fr1_item4_oversized_summary_rejected(tmp_path):
    p = _fresh(tmp_path, padding="x" * (64 * 1024))
    assert ur.session_segment(p, "claude-opus-5-5", NOW) == [ur.NO_DATA]


def test_fr1_item4_directory_rejected(tmp_path):
    d = tmp_path / "summary.json"
    d.mkdir()
    assert ur.session_segment(d, "claude-opus-5-5", NOW) == [ur.NO_DATA]


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="POSIX FIFO")
def test_fr1_item4_fifo_rejected_without_blocking(tmp_path):
    f = tmp_path / "summary.json"
    os.mkfifo(f)
    assert ur.session_segment(f, "claude-opus-5-5", NOW) == [ur.NO_DATA]


def test_fr1_item5_ids_stored_hashed(home):
    s3 = home / "projects" / "-proj-b" / "s3.jsonl"
    rec = json.loads(s3.read_text(encoding="utf-8").splitlines()[0])
    rec["message"]["id"] = "msg_PRIVATE_ID_TEXT"
    rec["message"]["content"][0]["id"] = "toolu_PRIVATE_TOOL_TEXT"
    s3.write_text(json.dumps(rec) + "\n", encoding="utf-8")
    ts = NOW.timestamp() - 3600
    os.utime(s3, (ts, ts))
    ur.refresh(home, _state(home), NOW)
    raw = (_state(home) / "cache.json").read_text(encoding="utf-8")
    assert "PRIVATE_ID_TEXT" not in raw and "PRIVATE_TOOL_TEXT" not in raw
    assert "msg_A" not in raw and "tu1" not in raw
    rep = ur.build_report(ur.load_cache(_state(home)), NOW, None)
    assert rep["main_tokens_by_model"]["claude-fable-5-2"]["output"] == 1500   # still deduped
    assert rep["skills"]["forge"] == 1


def test_fr1_item6_tool_calls_counted_without_a_model(home):
    s3 = home / "projects" / "-proj-b" / "s3.jsonl"
    rec = {"type": "assistant", "timestamp": "2026-12-06T10:00:00Z",
           "message": {"id": "msg_NOMODEL", "content": [
               {"type": "tool_use", "id": "tu_nm", "name": "Skill", "input": {"skill": "idle"}}]}}
    with open(s3, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec) + "\n")
    ts = NOW.timestamp() - 3600
    os.utime(s3, (ts, ts))
    ur.refresh(home, _state(home), NOW)
    rep = ur.build_report(ur.load_cache(_state(home)), NOW, None)
    assert rep["skills"]["idle"] == 1
    assert "ghost" not in rep["skills"]                       # <synthetic> still excluded
    assert set(rep["main_tokens_by_model"]) == {"claude-fable-5-2", "claude-opus-5-5",
                                                "claude-sonnet-5-5"}


def test_fr1_item7_meta_change_invalidates_the_agent_entry(home):
    meta = home / "projects" / "-proj-a" / "s1" / "subagents" / "agent-x1.meta.json"
    meta.unlink()
    state = _state(home)
    ur.refresh(home, state, NOW)
    assert ur.build_report(ur.load_cache(state), NOW, None)["agents_run"] == {
        "general-purpose (claude-opus-5-5)": 1}
    meta.write_text(json.dumps({"agentType": "bob"}), encoding="utf-8")
    ur.refresh(home, state, NOW)
    assert ur.build_report(ur.load_cache(state), NOW, None)["agents_run"] == {
        "bob (claude-opus-5-5)": 1}
    meta.write_text(json.dumps({"agentType": "web-fetch-x"}), encoding="utf-8")
    os.utime(meta, (NOW.timestamp() - 5, NOW.timestamp() - 5))
    ur.refresh(home, state, NOW)
    assert ur.build_report(ur.load_cache(state), NOW, None)["agents_run"] == {
        "web-fetch-x (claude-opus-5-5)": 1}
