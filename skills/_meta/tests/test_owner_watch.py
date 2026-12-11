"""Tests for skills/_meta/owner_watch.py (owner-decision relay and durable watcher).

Design: docs/plans/2026-12-08-owner-decision-relay-design.md, DW-1..DW-5.

Every test runs under a temporary HOME, XDG_STATE_HOME, XDG_CONFIG_HOME and AI_MAILBOX, with a
stub cpmail (OWNER_WATCH_CPMAIL) that records its calls and sends nothing. Reply mail is written
into the temporary mailbox with cpmail's own functions. Time is injected with OWNER_WATCH_NOW.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import importlib.machinery
import importlib.util
import json
import os
import shlex
import shutil
import socket
import subprocess
import sys
from pathlib import Path

import pytest

META = Path(__file__).resolve().parent.parent
SCRIPT = META / "owner_watch.py"
CPMAIL = META.parent / "cross-project-mail" / "scripts" / "cpmail"
REPO = META.parent.parent

T0 = dt.datetime(2026, 12, 1, tzinfo=dt.timezone.utc)

STUB = r'''
import json, os, sys
log = os.environ["STUB_LOG"]
argv = sys.argv[1:]
data = sys.stdin.read() if argv and argv[0] == "send" else ""
with open(log, "a", encoding="utf-8") as f:
    f.write(json.dumps({"argv": argv, "stdin": data}) + "\n")
if argv and argv[0] == "_detect-project":
    p = os.environ.get("STUB_PROJECT")
    if p:
        print(p)
        sys.exit(0)
    sys.exit(1)
rc = int(os.environ.get("STUB_RC", "0"))
if rc == 4:
    sys.stderr.write("cpmail: duplicate: unacked message 01EXISTINGMSGID0000000000 to ops_relay "
                     "already has dedupe key 'x'; not sent\n")
elif rc == 0:
    print("01STUBMSGID00000000000000")
else:
    sys.stderr.write("cpmail: boom\n")
sys.exit(rc)
'''


def iso(d: dt.datetime) -> str:
    return d.strftime("%Y-%m-%dT%H:%M:%SZ")


def hours(h: float) -> dt.datetime:
    return T0 + dt.timedelta(hours=h)


@pytest.fixture
def env(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    stub = tmp_path / "stub_cpmail.py"
    stub.write_text(STUB, encoding="utf-8")
    e = dict(os.environ)
    vals = {
        "HOME": str(home), "USERPROFILE": str(home),
        "XDG_STATE_HOME": str(tmp_path / "state"), "XDG_CONFIG_HOME": str(tmp_path / "config"),
        "AI_MAILBOX": str(tmp_path / "mailbox"),
        "OWNER_WATCH_CPMAIL": f"{shlex.quote(sys.executable)} {shlex.quote(str(stub))}",
        "OWNER_WATCH_CPMAIL_MODULE": str(CPMAIL),
        "STUB_LOG": str(tmp_path / "stub.log"), "OWNER_WATCH_NOW": iso(T0),
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    e.update(vals)
    for k in ("STUB_RC", "STUB_PROJECT"):
        e.pop(k, None)
    for k, v in vals.items():
        monkeypatch.setenv(k, v)
    return {"env": e, "tmp": tmp_path, "state": tmp_path / "state" / "owner-watch",
            "config": tmp_path / "config" / "owner-watch", "log": tmp_path / "stub.log"}


def run(env, *args, now=None, cwd=None, extra=None):
    e = dict(env["env"])
    if now is not None:
        e["OWNER_WATCH_NOW"] = iso(now)
    e.update(extra or {})
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True,
                          encoding="utf-8", env=e, cwd=cwd or str(env["tmp"]), timeout=60)


def stub_calls(env) -> list[dict]:
    if not env["log"].exists():
        return []
    return [json.loads(x) for x in env["log"].read_text(encoding="utf-8").splitlines() if x]


def ledger(env) -> list[dict]:
    p = env["state"] / "asks.jsonl"
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


ASK = ["ask", "--project", "proj_a", "--question", "Ship the new pricing page?",
       "--option", "Ship now", "--option", "Hold a week", "--default", "2",
       "--meanwhile", "Carry on with the checkout fixes"]


def ask(env, *extra, now=None, **kw):
    cp = run(env, *ASK, *extra, now=now or T0, **kw)
    assert cp.returncode == 0, cp.stderr
    return cp.stdout.strip().splitlines()[-1].split(":", 1)[1]


# ------------------------------------------------------------------ cpmail module for replies
def cpmail_module():
    loader = importlib.machinery.SourceFileLoader("test_ow_cpmail", str(CPMAIL))
    spec = importlib.util.spec_from_loader("test_ow_cpmail", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def reply(env, kind, ask_id, *, project="proj_a", sender="ops_relay", acked=False, **fields):
    mod = cpmail_module()
    label = "owner-delivered" if kind == "delivered" else "owner-answer"
    block = {"id": ask_id, **fields}
    body = f"Relay note.\n\n```owner_{kind}.v1\n{json.dumps(block)}\n```"
    mid = mod.ulid()
    envl = {"schema_version": "1", "msg_id": mid, "sent_at": iso(T0),
            "sender": {"project": sender, "agent": "x", "host": "h"},
            "recipient": {"project": project, "agent": None},
            "subject": f"{label} {ask_id}", "source_type": "ai_summary", "reply_to": None,
            "thread_id": mid, "labels": [label], "ack_state": "acked" if acked else "unread",
            "attachments": []}
    d = mod.acked_dir(project) if acked else mod.inbox_dir(project)
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{mid}.md"
    mod.atomic_write_text(path, mod.dump_message(envl, body))
    return path


def status(env, ask_id, now):
    cp = run(env, "status", ask_id, "--project", "proj_a", "--json", now=now)
    data = json.loads(cp.stdout)
    return cp.returncode, data["asks"][0]["state"] if data["asks"] else None


# ================================================================== DW-1 ask
def test_ask_sends_one_deduped_mail_and_writes_one_row(env):
    cp = run(env, *ASK)
    assert cp.returncode == 0, cp.stderr
    expect_id = hashlib.sha256("proj_a\nship the new pricing page?".encode()).hexdigest()[:12]
    assert f"relayed:{expect_id}" in cp.stdout
    calls = [c for c in stub_calls(env) if c["argv"][0] == "send"]
    assert len(calls) == 1
    argv = calls[0]["argv"]
    assert argv[argv.index("--to") + 1] == "ops_relay"
    assert argv[argv.index("--label") + 1] == "owner-decision"
    assert argv[argv.index("--dedupe-key") + 1] == f"owner-decision:proj_a:{expect_id}"
    assert argv[argv.index("--subject") + 1] == "Owner decision: proj_a: Ship the new pricing page?"
    body = calls[0]["stdin"]
    block = json.loads(body.split("```owner_decision.v1\n", 1)[1].split("\n```", 1)[0])
    assert block["id"] == expect_id and block["default_index"] == 2
    assert block["options"] == ["Ship now", "Hold a week"]
    assert block["class"] == "irreversible" and block["preauthorised"] is None
    assert block["reply_to"] == "proj_a" and block["asked_at"] == iso(T0)
    rows = ledger(env)
    assert len(rows) == 1 and rows[0]["event"] == "asked"
    assert rows[0]["msg_id"] == "01STUBMSGID00000000000000"


def test_repeat_ask_sends_nothing(env):
    first = ask(env)
    cp = run(env, *ASK)
    assert cp.returncode == 0
    assert f"relayed:{first}" in cp.stdout and "already sent" in cp.stdout
    assert len([c for c in stub_calls(env) if c["argv"][0] == "send"]) == 1
    assert len(ledger(env)) == 1


@pytest.mark.parametrize("opts,default", [
    (["only one"], 1),
    (["a", "b", "c", "d", "e"], 1),
    (["x" * 41, "b"], 1),
    (["a", "b"], 0),
    (["a", "b"], 3),
])
def test_ask_limits_enforced(env, opts, default):
    args = ["ask", "--project", "proj_a", "--question", "Q?", "--default", str(default),
            "--meanwhile", "m"]
    for o in opts:
        args += ["--option", o]
    cp = run(env, *args)
    assert cp.returncode == 2
    assert stub_calls(env) == [] and ledger(env) == []


def test_forty_char_option_and_four_options_allowed(env):
    args = ["ask", "--project", "proj_a", "--question", "Q?", "--default", "4", "--meanwhile", "m",
            "--option", "x" * 40, "--option", "b", "--option", "c", "--option", "d"]
    assert run(env, *args).returncode == 0
    assert ledger(env)[0]["default_index"] == 4


def test_class_reversible_and_preauthorised(env):
    ask(env, "--reversible", "--id", "rev1")
    ask(env, "--preauthorised", "if I say nothing, hold it", "--id", "pre1")
    rows = {r["id"]: r for r in ledger(env)}
    assert rows["rev1"]["class"] == "reversible"
    assert rows["pre1"]["class"] == "irreversible"
    assert rows["pre1"]["preauthorised"] == "if I say nothing, hold it"
    body = [c for c in stub_calls(env) if c["argv"][0] == "send"][1]["stdin"]
    assert '"if I say nothing, hold it"' in body
    cp = run(env, *ASK, "--reversible", "--preauthorised", "q")
    assert cp.returncode == 2


def test_dry_run_sends_and_writes_nothing(env):
    cp = run(env, *ASK, "--dry-run")
    assert cp.returncode == 0
    assert "```owner_decision.v1" in cp.stdout
    assert stub_calls(env) == []
    assert not env["state"].exists()


def test_cpmail_duplicate_counts_as_sent(env):
    cp = run(env, *ASK, extra={"STUB_RC": "4"})
    assert cp.returncode == 0, cp.stderr
    rows = ledger(env)
    assert len(rows) == 1 and rows[0]["dedupe"] is True
    assert rows[0]["msg_id"] == "01EXISTINGMSGID0000000000"


def test_cpmail_failure_writes_no_row(env):
    cp = run(env, *ASK, extra={"STUB_RC": "1"})
    assert cp.returncode == 1
    assert ledger(env) == []


def test_project_comes_from_cpmail_detect(env):
    args = [a for a in ASK if a not in ("--project", "proj_a")]
    cp = run(env, *args, extra={"STUB_PROJECT": "detected_p"})
    assert cp.returncode == 0, cp.stderr
    assert ledger(env)[0]["project"] == "detected_p"
    assert stub_calls(env)[0]["argv"][0] == "_detect-project"


# ================================================================== DW-2 status: every cell
@pytest.mark.parametrize("cls", ["reversible", "irreversible", "preauthorised"])
def test_answered_in_every_class(env, cls):
    extra = {"reversible": ["--reversible"], "irreversible": [],
             "preauthorised": ["--preauthorised", "go with the default"]}[cls]
    i = ask(env, *extra)
    reply(env, "answer", i, option_index=1, answered_at=iso(hours(1)))
    assert status(env, i, hours(2)) == (0, "answered")


@pytest.mark.parametrize("cls", ["reversible", "preauthorised"])
@pytest.mark.parametrize("delivered", [True, False])
def test_reversible_and_preauthorised_allowed_at_once(env, cls, delivered):
    extra = {"reversible": ["--reversible"],
             "preauthorised": ["--preauthorised", "go with the default"]}[cls]
    i = ask(env, *extra)
    if delivered:
        reply(env, "delivered", i, delivered_at=iso(hours(0)))
    assert status(env, i, T0) == (0, "default-allowed")        # the moment it is sent
    assert status(env, i, hours(1000)) == (0, "default-allowed")


def test_later_answer_wins_over_default(env):
    i = ask(env, "--reversible")
    assert status(env, i, T0) == (0, "default-allowed")
    reply(env, "answer", i, option_index=1, answered_at=iso(hours(5)))
    cp = run(env, "status", i, "--project", "proj_a", "--json", now=hours(6))
    rec = json.loads(cp.stdout)["asks"][0]
    assert cp.returncode == 0 and rec["state"] == "answered" and rec["answer_index"] == 1


@pytest.mark.parametrize("delivered", [True, False])
def test_irreversible_never_proceeds_on_silence(env, delivered):
    i = ask(env)
    if delivered:
        reply(env, "delivered", i, delivered_at=iso(hours(1)))
    assert status(env, i, T0) == (1, "waiting")
    assert status(env, i, hours(24 * 365)) == (1, "waiting")


def test_reply_from_other_sender_or_bad_index_is_ignored(env):
    i = ask(env)
    reply(env, "answer", i, sender="someone_else", option_index=1)
    reply(env, "answer", i, option_index=7)
    reply(env, "delivered", i, sender="someone_else", delivered_at=iso(hours(0)))
    assert status(env, i, hours(500)) == (1, "waiting")


def test_acked_reply_is_read_and_mail_is_untouched(env):
    i = ask(env, "--reversible")
    p_del = reply(env, "delivered", i, delivered_at=iso(hours(1)))
    p_ans = reply(env, "answer", i, acked=True, option_index=2)
    before = {p: p.read_bytes() for p in (p_del, p_ans)}
    assert status(env, i, hours(2)) == (0, "answered")
    for p, b in before.items():
        assert p.exists() and p.read_bytes() == b          # never moved, never marked read
    # recorded once in the ledger, not again on a second look
    status(env, i, hours(3))
    assert len([r for r in ledger(env) if r["event"] == "answered"]) == 1


def test_status_unknown_id_exits_1(env):
    cp = run(env, "status", "nope", "--project", "proj_a")
    assert cp.returncode == 1


# ================================================================== DW-3 check
def git(root, *args):
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True,
                   env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x",
                        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@x",
                        "GIT_CONFIG_NOSYSTEM": "1"})


@pytest.fixture
def repo(env):
    if shutil.which("git") is None:
        pytest.skip("git not installed")
    root = env["tmp"] / "repo"
    root.mkdir()
    git(root, "init", "-q")
    (root / "tasks.md").write_text("# Tasks\n- old item awaiting owner decision\n", encoding="utf-8")
    git(root, "add", "tasks.md")
    git(root, "commit", "-q", "-m", "init")
    return root


def add_line(root, text, name="tasks.md"):
    p = root / name
    old = p.read_text(encoding="utf-8") if p.exists() else ""
    p.write_text(old + text + "\n", encoding="utf-8")


def check(env, root, *args):
    return run(env, "check", "--project-root", str(root), *args)


def test_check_existing_prose_is_advisory(env, repo):
    cp = check(env, repo)
    assert cp.returncode == 0
    assert "advisory: 1 existing" in cp.stdout


def test_check_added_line_without_marker_fails(env, repo):
    add_line(repo, "- [ ] pricing: blocked on the owner")
    cp = check(env, repo)
    assert cp.returncode == 1
    assert "tasks.md:3:" in cp.stdout and " ask --question" in cp.stdout


def test_check_relayed_marker_must_match_ledger(env, repo):
    add_line(repo, "- [ ] pricing: needs owner sign-off relayed:abc123")
    assert check(env, repo, "--project", "proj_a").returncode == 1
    ask(env, "--id", "abc123")
    assert check(env, repo, "--project", "proj_a").returncode == 0


@pytest.mark.parametrize("line,rc", [
    ("- waits on owner no-relay: owner is in this session", 0),
    ("- waits on owner no-relay:", 1),
    ("- waits on owner no-relay:   ", 1),
    ("- unrelated new line", 0),
])
def test_check_no_relay_needs_reason(env, repo, line, rc):
    add_line(repo, line)
    assert check(env, repo).returncode == rc


def test_check_untracked_file_counts_as_added(env, repo):
    add_line(repo, "- owner decision on the hosting plan", name="session_control.md")
    cp = check(env, repo)
    assert cp.returncode == 1 and "session_control.md:1:" in cp.stdout


def test_check_since_rev_covers_committed_lines(env, repo):
    base = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True,
                          text=True, check=True).stdout.strip()
    add_line(repo, "- awaiting user review of the copy")
    git(repo, "commit", "-qam", "more")
    assert check(env, repo).returncode == 0              # versus HEAD: nothing added
    assert check(env, repo, "--since", base).returncode == 1
    assert check(env, repo, "--since", "no-such-rev").returncode == 2


def test_check_repo_without_commits_treats_files_as_added(env):
    if shutil.which("git") is None:
        pytest.skip("git not installed")
    root = env["tmp"] / "fresh"
    root.mkdir()
    git(root, "init", "-q")
    (root / "tasks.md").write_text("- needs the owner\n", encoding="utf-8")
    git(root, "add", "tasks.md")
    assert check(env, root).returncode == 1


def test_check_extra_file(env, repo):
    (repo / "NOTES.md").write_text("x\n", encoding="utf-8")
    git(repo, "add", "NOTES.md")
    git(repo, "commit", "-qm", "n")
    add_line(repo, "- user decision pending", name="NOTES.md")
    assert check(env, repo).returncode == 0
    assert check(env, repo, "--file", "NOTES.md").returncode == 1


def test_check_non_git_is_advisory(env):
    d = env["tmp"] / "plain"
    d.mkdir()
    (d / "tasks.md").write_text("- blocked on the owner\n", encoding="utf-8")
    cp = check(env, d)
    assert cp.returncode == 0
    assert "advisory only" in cp.stdout and "advisory: 1" in cp.stdout


def test_exit_with_docs_has_step_6b_and_report_line():
    text = (REPO / "commands" / "exit-with-docs.md").read_text(encoding="utf-8")
    assert "6b." in text and "owner_watch.py check" in text
    assert "Owner decisions: [N sent / none / check unavailable]" in text


# ================================================================== DW-4 beat
def test_beat_passes_return_code_through_and_records_it(env):
    cp = run(env, "beat", "--job", "nightly", "--every", "1d", "--",
             sys.executable, "-c", "import sys; sys.exit(3)")
    assert cp.returncode == 3
    job = json.loads((env["state"] / "jobs" / "nightly.json").read_text(encoding="utf-8"))
    assert job["last_rc"] == 3 and job["runs"] == 1 and job["every"] == "1d"
    cp = run(env, "beat", "--job", "nightly", "--", sys.executable, "-c", "pass")
    assert cp.returncode == 0
    job = json.loads((env["state"] / "jobs" / "nightly.json").read_text(encoding="utf-8"))
    assert job["last_rc"] == 0 and job["runs"] == 2


def test_beat_rejects_bad_job_name(env):
    assert run(env, "beat", "--job", "bad/name", "--declare", "--every", "1h").returncode == 2


def scan(env, now):
    cp = run(env, "scan", "--now", iso(now))
    assert cp.returncode == 0, cp.stderr
    report = json.loads((env["state"] / "report.json").read_text(encoding="utf-8"))
    digest = (env["state"] / "digest.txt").read_text(encoding="utf-8")
    return report, digest


def kinds(report):
    return {f["kind"] for f in report["findings"]}


def test_scan_reports_never_ran_failed_and_stale_jobs(env):
    assert run(env, "beat", "--declare", "--job", "declared", "--every", "1d").returncode == 0
    run(env, "beat", "--job", "failing", "--every", "1d", "--", sys.executable, "-c",
        "import sys; sys.exit(1)")
    run(env, "beat", "--job", "fine", "--every", "1h", "--", sys.executable, "-c", "pass")
    report, _ = scan(env, hours(1))
    assert kinds(report) == {"job-failed"}                      # fine is not stale yet
    report, digest = scan(env, hours(25))
    fps = {f["fingerprint"] for f in report["findings"]}
    assert {"job-never-ran:declared", "job-failed:failing", "job-stale:fine"} <= fps
    assert "declared" in digest and "fine" in digest


# ================================================================== DW-5 scan
def test_scan_takes_in_replies_before_reporting(env):
    i = ask(env)
    report, _ = scan(env, hours(50))
    assert "relay-not-picked-up" in kinds(report)
    reply(env, "delivered", i, delivered_at=iso(hours(51)))
    report, digest = scan(env, hours(52))
    assert "relay-not-picked-up" not in kinds(report)
    assert "ask-unanswered" in kinds(report) and digest == ""   # reminder due only after 72 h
    report, digest = scan(env, hours(51 + 72))
    assert "irreversible, waits for an answer" in digest
    reply(env, "answer", i, option_index=1)
    report, _ = scan(env, hours(51 + 73))
    assert not {"ask-unanswered", "relay-not-picked-up"} & kinds(report)


@pytest.mark.parametrize("extra", [["--reversible"], ["--preauthorised", "go with the default"]])
def test_scan_reversible_gets_no_reminder_but_relay_finding_stays(env, extra):
    i = ask(env, *extra)
    report, digest = scan(env, hours(47))
    assert report["findings"] == [] and digest == ""
    report, digest = scan(env, hours(48))
    assert kinds(report) == {"relay-not-picked-up"} and "not confirmed delivered" in digest
    reply(env, "delivered", i, delivered_at=iso(hours(49)))
    for h in (50, 49 + 72, 49 + 300):
        report, digest = scan(env, hours(h))
        assert report["findings"] == [] and digest == ""


def test_scan_alerts_once_then_after_cooldown(env):
    run(env, "beat", "--job", "j", "--every", "1d", "--", sys.executable, "-c", "raise SystemExit(2)")
    _, d1 = scan(env, hours(1))
    _, d2 = scan(env, hours(2))
    _, d3 = scan(env, hours(1 + 24))
    assert "job j last run exited 2" in d1 and d2 == "" and "exited 2" in d3


def test_scan_cleared_condition_rearms(env):
    run(env, "beat", "--job", "j", "--every", "1d", "--", sys.executable, "-c", "raise SystemExit(2)")
    scan(env, hours(1))
    run(env, "beat", "--job", "j", "--", sys.executable, "-c", "pass", now=hours(2))
    _, d = scan(env, hours(3))
    assert d == ""
    run(env, "beat", "--job", "j", "--", sys.executable, "-c", "raise SystemExit(5)", now=hours(4))
    _, d = scan(env, hours(5))
    assert "exited 5" in d


def test_scan_digest_capped_at_12_lines(env):
    for n in range(20):
        run(env, "beat", "--job", f"j{n}", "--every", "1d", "--", sys.executable, "-c",
            "raise SystemExit(1)")
    report, digest = scan(env, hours(1))
    lines = digest.splitlines()
    assert len(report["findings"]) == 20 and len(lines) == 12
    assert "and 9 more" in lines[-1]
    _, digest2 = scan(env, hours(2))                  # the 9 not yet alerted come next
    assert len(digest2.splitlines()) == 9


def test_scan_survives_missing_or_broken_projects_txt(env):
    report, _ = scan(env, hours(1))
    assert any("projects.txt missing" in p for p in report["problems"])
    env["config"].mkdir(parents=True)
    (env["config"] / "projects.txt").mkdir()          # a directory: unreadable as a file
    report, _ = scan(env, hours(2))
    assert any("unreadable" in p for p in report["problems"])


def test_scan_counts_possible_unsent_per_project(env):
    proj = env["tmp"] / "someproj"
    proj.mkdir()
    (proj / "tasks.md").write_text("- blocked on the owner\n- needs owner no-relay: here\n- x\n",
                                   encoding="utf-8")
    env["config"].mkdir(parents=True)
    (env["config"] / "projects.txt").write_text(
        f"# roots\n{proj}\n{env['tmp'] / 'gone'}\n", encoding="utf-8")
    report, digest = scan(env, hours(1))
    f = [x for x in report["findings"] if x["kind"] == "possible-unsent-decisions"]
    assert len(f) == 1 and "1 possible unsent" in f[0]["detail"]
    assert any("does not exist" in p for p in report["problems"])
    assert "possible unsent" in digest


def test_scan_exit_1_when_outputs_cannot_be_written(env):
    env["state"].parent.mkdir(parents=True)
    env["state"].write_text("not a dir", encoding="utf-8")
    cp = run(env, "scan")
    assert cp.returncode == 1


def _load_owner_watch():
    spec = importlib.util.spec_from_file_location("owner_watch_under_test", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_scan_runs_no_subprocess_no_network_and_sends_no_mail(env, monkeypatch):
    i = ask(env)
    reply(env, "delivered", i, delivered_at=iso(hours(1)))
    run(env, "beat", "--declare", "--job", "d", "--every", "1h")
    calls_before = len(stub_calls(env))
    mod = _load_owner_watch()

    def boom(*a, **k):
        raise AssertionError("scan must not spawn a process or open a socket")

    for name in ("run", "call", "Popen", "check_output"):
        monkeypatch.setattr(subprocess, name, boom)
    monkeypatch.setattr(socket, "socket", boom)
    monkeypatch.setattr(socket, "create_connection", boom)
    assert mod.main(["scan", "--now", iso(hours(100))]) == 0
    assert len(stub_calls(env)) == calls_before
    report = json.loads((env["state"] / "report.json").read_text(encoding="utf-8"))
    assert {"ask-unanswered", "job-never-ran"} <= kinds(report)
    leftovers = [p.name for p in env["state"].iterdir() if p.name.endswith(".tmp")]
    assert leftovers == []


def test_atomic_write_keeps_old_file_on_failure(env, monkeypatch, tmp_path):
    mod = _load_owner_watch()
    target = tmp_path / "out" / "report.json"
    mod.atomic_write(target, "old\n")

    def fail(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(OSError):
        mod.atomic_write(target, "new\n")
    assert target.read_text(encoding="utf-8") == "old\n"
    assert [p.name for p in target.parent.iterdir()] == ["report.json"]


def test_portability_lint_clean():
    cp = subprocess.run([sys.executable, str(META / "portability_lint.py"), "check", str(SCRIPT)],
                        capture_output=True, text=True)
    assert cp.returncode == 0, cp.stdout + cp.stderr


# ================================================================== fix round 1 (review findings)
def test_fr1_status_id_is_scoped_to_detected_project(env):
    i = ask(env, "--reversible", "--id", "shared1")                        # proj_a: allowed at once
    args = [a if a != "proj_a" else "proj_b" for a in ASK]
    assert run(env, *args, "--id", "shared1").returncode == 0               # proj_b: irreversible
    cp = run(env, "status", i, extra={"STUB_PROJECT": "proj_b"})
    assert cp.returncode == 1                                               # proj_b's ask, not proj_a's
    cp = run(env, "status", i)                                              # nothing detected, two holders
    assert cp.returncode == 2


def test_fr1_check_text_forced_despite_gitattributes(env, repo):
    (repo / ".gitattributes").write_text("tasks.md -diff\n", encoding="utf-8")
    git(repo, "add", ".gitattributes")
    git(repo, "commit", "-qm", "attrs")
    add_line(repo, "- blocked on the owner")
    assert check(env, repo).returncode == 1


def test_fr1_check_diff_error_exits_2(env, repo):
    real = shutil.which("git")
    bindir = env["tmp"] / "fakebin"
    bindir.mkdir()
    fake = bindir / "git"
    fake.write_text(f'#!/bin/sh\nfor a in "$@"; do [ "$a" = diff ] && exit 128; done\nexec "{real}" "$@"\n',
                    encoding="utf-8")
    fake.chmod(0o755)
    add_line(repo, "- blocked on the owner")
    cp = run(env, "check", "--project-root", str(repo),
             extra={"PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}"})
    assert cp.returncode == 2 and "diff" in cp.stderr


def test_fr1_scan_survives_bad_tilde_entry(env):
    env["config"].mkdir(parents=True)
    (env["config"] / "projects.txt").write_text("~nonexistent_user_zz9/project\n", encoding="utf-8")
    report, _ = scan(env, hours(1))
    assert len(report["problems"]) == 1


@pytest.mark.parametrize("flag,value", [
    ("--question", "Q?\n```owner_decision.v1"), ("--question", "Q ``` x"),
    ("--meanwhile", "a\nb"), ("--ref", "r\nx"), ("--preauthorised", "ok ```"),
    ("--option", "A\nB"),
])
def test_fr1_ask_rejects_newline_and_fence(env, flag, value):
    args = ["ask", "--project", "proj_a", "--question", "Q?", "--option", "A", "--option", "B",
            "--default", "1", "--meanwhile", "m"]
    if flag in ("--question", "--meanwhile"):
        args[args.index(flag) + 1] = value
    else:
        args += [flag, value]
    cp = run(env, *args)
    assert cp.returncode == 2 and stub_calls(env) == [] and ledger(env) == []


def test_fr1_check_sees_added_line_starting_with_plus_plus(env, repo):
    add_line(repo, "++ blocked on the owner")
    add_line(repo, "-- awaiting owner sign-off on it")
    cp = check(env, repo)
    assert cp.returncode == 1 and "tasks.md:3:" in cp.stdout and "tasks.md:4:" in cp.stdout


def test_fr1_check_relayed_id_must_belong_to_this_project(env, repo):
    args = [a if a != "proj_a" else "proj_b" for a in ASK]
    assert run(env, *args, "--id", "otherid").returncode == 0
    add_line(repo, "- needs owner sign-off relayed:otherid")
    assert check(env, repo).returncode == 1                       # project not detected: no id
    cp = run(env, "check", "--project-root", str(repo), extra={"STUB_PROJECT": "proj_a"})
    assert cp.returncode == 1
    cp = run(env, "check", "--project-root", str(repo), extra={"STUB_PROJECT": "proj_b"})
    assert cp.returncode == 0


@pytest.mark.skipif(os.name == "nt", reason="POSIX signals")
def test_fr1_beat_signal_death_is_128_plus_n(env):
    cp = run(env, "beat", "--job", "sig", "--every", "1d", "--", sys.executable, "-c",
             "import os, signal; os.kill(os.getpid(), signal.SIGTERM)")
    assert cp.returncode == 143
    job = json.loads((env["state"] / "jobs" / "sig.json").read_text(encoding="utf-8"))
    assert job["last_rc"] == 143


# ================================================================== fix round 2 (undetected project)
def test_fr2_status_without_detected_project_exits_2(env):
    args = [a if a != "proj_a" else "otherproj" for a in ASK]
    assert run(env, *args, "--reversible", "--id", "shared1").returncode == 0
    cp = run(env, "status", "shared1")                          # stub _detect-project exits 1
    assert cp.returncode == 2 and "--project" in cp.stderr
    cp = run(env, "status")
    assert cp.returncode == 2 and "--project" in cp.stderr
    assert run(env, "status", "shared1", "--project", "otherproj").returncode == 0


def test_fr2_check_without_detected_project_accepts_no_relayed_id(env, repo):
    args = [a if a != "proj_a" else "otherproj" for a in ASK]
    assert run(env, *args, "--id", "shared1").returncode == 0
    add_line(repo, "- needs owner sign-off relayed:shared1")
    cp = check(env, repo)
    assert cp.returncode == 1
    assert "could not be detected" in cp.stdout and "--project NAME" in cp.stdout
    assert check(env, repo, "--project", "otherproj").returncode == 0
    assert check(env, repo, "--project", "proj_a").returncode == 1
