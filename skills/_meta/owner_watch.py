#!/usr/bin/env python3
"""owner_watch.py -- owner-decision relay and durable, model-free watcher.

Design: docs/plans/2026-12-08-owner-decision-relay-design.md

A project blocked on the owner, or whose scheduled jobs fail, must reach the owner without
any AI session being open. Five commands:

    ask     send one owner decision to ops_relay by cpmail (deduped) and record it
    status  what may the project do now (answered / default-allowed / waiting)
    check   close-out gate: an ADDED owner-wait line in tasks.md / session_control.md must
            carry `relayed:<id>` (id in the ledger) or `no-relay: <reason>`
    beat    heartbeat for a scheduled job (`--declare`, or wrap `-- CMD ARGS...`)
    scan    the hourly pass: no model, no network, no mail sent; writes report.json and
            digest.txt atomically

State lives outside every repo:

    $XDG_STATE_HOME/owner-watch/   (default ~/.local/state/owner-watch/)
        asks.jsonl     append-only ledger (asked / delivered / answered rows)
        jobs/<job>.json
        alerts.json    fingerprint -> last alerted time
        report.json    owner-watch-report.v1
        digest.txt     at most 12 lines; empty when nothing is new or due
    $XDG_CONFIG_HOME/owner-watch/projects.txt   (default ~/.config/...) one root per line

The cpmail command is OWNER_WATCH_CPMAIL when set (tests use a stub), else `cpmail` on PATH,
else the sibling skills/cross-project-mail/scripts/cpmail. Reply intake LOADS cpmail's own
functions (list_active, list_acked, load_message) from OWNER_WATCH_CPMAIL_MODULE or the
sibling script; it never calls `cpmail read`, which would flip unread mail to read. Only the
fenced JSON block of a reply is parsed; a body is data and is never executed or shown.

Time is OWNER_WATCH_NOW (ISO 8601) when set, else `--now` on scan, else the clock.

Stdlib only (cpmail's own PyYAML arrives through its module, for intake only).
"""
from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import importlib.machinery
import importlib.util
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Optional

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from portable_cli import run_cli  # noqa: E402
from portable_lock import file_lock  # noqa: E402

RELAY_PROJECT = "ops_relay"
LABEL_ASK = "owner-decision"
LABEL_DELIVERED = "owner-delivered"
LABEL_ANSWER = "owner-answer"
REPORT_SCHEMA = "owner-watch-report.v1"

PROJECT_PAT = re.compile(r"^[a-z0-9_-]{1,64}$")     # cpmail's own project slug rule
ID_PAT = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
JOB_PAT = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
EVERY_PAT = re.compile(r"^([1-9][0-9]{0,4})([hd])$")

MAX_OPTIONS, MIN_OPTIONS, OPTION_CAP = 4, 2, 40
TEXT_CAP = 500
SUBJECT_CAP = 200          # cpmail's subject cap
DIGEST_CAP = 12

H = 3600.0
UNDELIVERED_AFTER_S = 48 * H
ASK_COOLDOWN_S = 72 * H
JOB_COOLDOWN_S = 24 * H
DEFAULT_EVERY = "1d"

WATCHED_FILES = ("tasks.md", "session_control.md")
OWNER_WAIT = re.compile(
    r"awaiting (?:user|owner)"
    r"|waits? on (?:the )?(?:owner|user)"
    r"|(?:owner|user) (?:decision|review|action|sign-off)"
    r"|needs (?:the )?(?:owner|user)"
    r"|blocked on (?:the )?(?:owner|user)",
    re.IGNORECASE,
)
RELAYED = re.compile(r"relayed:([A-Za-z0-9._-]{1,64})")
NO_RELAY = re.compile(r"no-relay:[ \t]*(\S.*)?")


# ------------------------------------------------------------------ paths and time
def state_dir() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base).expanduser() / "owner-watch"


def config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base).expanduser() / "owner-watch"


def ledger_path() -> Path:
    return state_dir() / "asks.jsonl"


def jobs_dir() -> Path:
    return state_dir() / "jobs"


def parse_time(text) -> Optional[_dt.datetime]:
    if not text or not isinstance(text, str):
        return None
    t = text.strip()
    if t.endswith("Z"):
        t = t[:-1] + "+00:00"
    try:
        d = _dt.datetime.fromisoformat(t)
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=_dt.timezone.utc)
    return d.astimezone(_dt.timezone.utc)


def iso(d: _dt.datetime) -> str:
    return d.astimezone(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def now_utc(override: Optional[str] = None) -> _dt.datetime:
    for cand in (override, os.environ.get("OWNER_WATCH_NOW")):
        if cand:
            d = parse_time(cand)
            if d is None:
                raise SystemExit(f"owner_watch: bad time {cand!r} (want ISO 8601)")
            return d
    return _dt.datetime.now(_dt.timezone.utc)


def age_s(later: _dt.datetime, earlier: Optional[_dt.datetime]) -> Optional[float]:
    return None if earlier is None else (later - earlier).total_seconds()


def human_age(seconds: Optional[float]) -> str:
    if seconds is None:
        return "?"
    if seconds < 2 * H:
        return f"{int(seconds // 60)}m"
    if seconds < 48 * H:
        return f"{int(seconds // H)}h"
    return f"{int(seconds // (24 * H))}d"


def every_seconds(every: str) -> Optional[float]:
    m = EVERY_PAT.match(every or "")
    if not m:
        return None
    return int(m.group(1)) * (H if m.group(2) == "h" else 24 * H)


# ------------------------------------------------------------------ atomic files
def atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


# ------------------------------------------------------------------ ledger
def ledger_rows() -> list[dict]:
    rows = []
    try:
        text = ledger_path().read_text(encoding="utf-8")
    except OSError:
        return rows
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue           # a torn or hand-damaged line never stops the reader
        if isinstance(row, dict):
            rows.append(row)
    return rows


def append_rows(rows: list[dict]) -> None:
    if not rows:
        return
    path = ledger_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with file_lock(str(path) + ".lock", exclusive=True, blocking=True, timeout=10):
        with open(path, "a", encoding="utf-8", newline="\n") as f:
            for row in rows:
                f.write(json.dumps(row, sort_keys=True, ensure_ascii=True) + "\n")
            f.flush()
            os.fsync(f.fileno())


def fold(rows: list[dict]) -> dict:
    """(project, id) -> ask record with delivery and answer folded in."""
    asks: dict = {}
    for r in rows:
        key = (r.get("project"), r.get("id"))
        ev = r.get("event")
        if ev == "asked":
            if key in asks:
                continue
            asks[key] = {
                "id": r.get("id"), "project": r.get("project"), "class": r.get("class"),
                "preauthorised": r.get("preauthorised"), "default_index": r.get("default_index"),
                "options": r.get("options") or [], "question": r.get("question") or "",
                "asked_at": r.get("asked_at") or r.get("at"), "msg_id": r.get("msg_id"),
                "delivered_at": None, "answer_index": None, "answered_at": None,
                "seen_msg_ids": set(),
            }
    for r in rows:
        rec = asks.get((r.get("project"), r.get("id")))
        if rec is None:
            continue
        ev = r.get("event")
        if r.get("msg_id") and ev in ("delivered", "answered"):
            rec["seen_msg_ids"].add(r["msg_id"])
        if ev == "delivered" and rec["delivered_at"] is None:
            rec["delivered_at"] = r.get("delivered_at")
        elif ev == "answered" and rec["answer_index"] is None:
            rec["answer_index"] = r.get("option_index")
            rec["answered_at"] = r.get("answered_at")
    return asks


def ledger_ids(project: Optional[str] = None) -> set:
    """Asked ids, limited to one project when it is known."""
    return {r.get("id") for r in ledger_rows() if r.get("event") == "asked" and r.get("id")
            and (project is None or r.get("project") == project)}


# ------------------------------------------------------------------ the default rule
def ask_state(rec: dict, now: _dt.datetime) -> tuple[str, str]:
    """(state, reason) for one ask, per the design's default-rule table (owner, 2026-12-08):
    an answer always wins; a reversible or pre-authorised ask may take its default at once;
    an irreversible ask never moves on silence."""
    if rec.get("answer_index"):
        return "answered", f"owner chose option {rec['answer_index']}"
    if rec.get("class") == "reversible" or bool(rec.get("preauthorised")):
        return "default-allowed", (f"default option {rec.get('default_index')} allowed at once; "
                                   "a later owner answer wins")
    if parse_time(rec.get("delivered_at")) is None:
        return "waiting", "irreversible, no delivery confirmation yet"
    return "waiting", "irreversible: silence never moves it"


# ------------------------------------------------------------------ cpmail access
def cpmail_argv() -> list[str]:
    env = os.environ.get("OWNER_WATCH_CPMAIL")
    if env:
        return shlex.split(env, posix=(os.name != "nt"))
    found = shutil.which("cpmail")
    if found:
        return [found]
    sibling = _HERE.parent / "cross-project-mail" / "scripts" / "cpmail"
    return [sys.executable, str(sibling)]


def detect_project(cwd: Optional[str] = None) -> Optional[str]:
    try:
        cp = subprocess.run(cpmail_argv() + ["_detect-project"], cwd=cwd, capture_output=True,
                            text=True, encoding="utf-8", errors="replace", timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    name = (cp.stdout or "").strip().splitlines()
    if cp.returncode != 0 or not name or not PROJECT_PAT.match(name[-1].strip()):
        return None
    return name[-1].strip()


_CPMAIL_MODULE = None


def load_cpmail_module():
    """cpmail's own functions, loaded from its script (no .py suffix). None if unavailable."""
    global _CPMAIL_MODULE
    if _CPMAIL_MODULE is not None:
        return _CPMAIL_MODULE
    cands = []
    if os.environ.get("OWNER_WATCH_CPMAIL_MODULE"):
        cands.append(Path(os.environ["OWNER_WATCH_CPMAIL_MODULE"]).expanduser())
    cands.append(_HERE.parent / "cross-project-mail" / "scripts" / "cpmail")
    found = shutil.which("cpmail")
    if found:
        cands.append(Path(found).resolve())
    for path in cands:
        if not path.is_file():
            continue
        try:
            loader = importlib.machinery.SourceFileLoader("owner_watch_cpmail", str(path))
            spec = importlib.util.spec_from_loader("owner_watch_cpmail", loader)
            mod = importlib.util.module_from_spec(spec)
            loader.exec_module(mod)
        except (Exception, SystemExit):     # pyyaml missing makes cpmail sys.exit at import
            continue
        if all(hasattr(mod, n) for n in ("list_active", "list_acked", "load_message")):
            _CPMAIL_MODULE = mod
            return mod
    return None


FENCE = re.compile(r"```[ \t]*(owner_[a-z_]+\.v1)[ \t]*\r?\n(.*?)\r?\n[ \t]*```", re.DOTALL)


def fenced_block(body: str, kind: str) -> Optional[dict]:
    for m in FENCE.finditer(body or ""):
        if m.group(1) != kind:
            continue
        try:
            data = json.loads(m.group(2))
        except ValueError:
            return None
        return data if isinstance(data, dict) else None
    return None


def intake(project: str, asks: dict, now: _dt.datetime) -> tuple[list[dict], Optional[str]]:
    """Read the project's mail (active and acked) for owner-delivered / owner-answer replies to
    its asks, read-only on the mailbox, and return the new ledger rows. Never marks mail read."""
    mod = load_cpmail_module()
    if mod is None:
        return [], "reply intake unavailable (cpmail module could not be loaded)"
    mine = {k[1]: v for k, v in asks.items() if k[0] == project}
    if not mine:
        return [], None
    seen = set()
    for rec in mine.values():
        seen |= rec["seen_msg_ids"]
    new_rows: list[dict] = []
    try:
        paths = list(mod.list_active(project)) + list(mod.list_acked(project))
    except Exception as e:  # noqa: BLE001 - a broken mailbox never stops the scan
        return [], f"reply intake failed: {type(e).__name__}"
    for path in paths:
        try:
            env, body = mod.load_message(path)
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(env, dict):
            continue
        labels = env.get("labels") or []
        sender = (env.get("sender") or {}).get("project") if isinstance(env.get("sender"), dict) else None
        if sender != RELAY_PROJECT:
            continue           # only the relay may confirm delivery or carry an answer
        msg_id = env.get("msg_id")
        if not msg_id or msg_id in seen:
            continue
        if LABEL_DELIVERED in labels:
            data = fenced_block(body, "owner_delivered.v1")
            rec = mine.get((data or {}).get("id"))
            if rec is None:
                continue
            delivered = parse_time(data.get("delivered_at")) or parse_time(str(env.get("sent_at") or ""))
            if delivered is None:
                continue
            new_rows.append({"event": "delivered", "id": rec["id"], "project": project,
                             "delivered_at": iso(delivered), "msg_id": msg_id, "at": iso(now)})
            seen.add(msg_id)
        elif LABEL_ANSWER in labels:
            data = fenced_block(body, "owner_answer.v1")
            rec = mine.get((data or {}).get("id"))
            if rec is None:
                continue
            idx = data.get("option_index")
            if not isinstance(idx, int) or isinstance(idx, bool) or not 1 <= idx <= len(rec["options"]):
                continue
            answered = parse_time(data.get("answered_at")) or parse_time(str(env.get("sent_at") or "")) or now
            new_rows.append({"event": "answered", "id": rec["id"], "project": project,
                             "option_index": idx, "answered_at": iso(answered),
                             "msg_id": msg_id, "at": iso(now)})
            seen.add(msg_id)
    return new_rows, None


def refresh(projects: set, now: _dt.datetime) -> tuple[dict, list[str]]:
    """Run intake for the given projects, record what is new, and return the folded ledger."""
    asks = fold(ledger_rows())
    problems: list[str] = []
    rows: list[dict] = []
    for project in sorted(p for p in projects if p):
        new, problem = intake(project, asks, now)
        rows += new
        if problem:
            problems.append(f"{project}: {problem}")
    if rows:
        append_rows(rows)
        asks = fold(ledger_rows())
    return asks, problems


# ------------------------------------------------------------------ ask
def norm_question(q: str) -> str:
    return " ".join(q.split()).lower()


def default_id(project: str, question: str) -> str:
    return hashlib.sha256(f"{project}\n{norm_question(question)}".encode("utf-8")).hexdigest()[:12]


def build_message(block: dict) -> tuple[str, str]:
    project, question = block["project"], block["question"]
    subject = f"Owner decision: {project}: {' '.join(question.split())}"
    if len(subject) > SUBJECT_CAP:
        subject = subject[: SUBJECT_CAP - 3].rstrip() + "..."
    lines = [f"Owner decision needed for project {project}.", "",
             f"Question: {question}", "Options:"]
    for i, opt in enumerate(block["options"], 1):
        lines.append(f"  {i}. {opt}" + ("  (default)" if i == block["default_index"] else ""))
    if block["class"] == "reversible":
        lines.append("Class: reversible. The project acts on the default now; "
                     "an answer from the owner wins whenever it arrives.")
    elif block["preauthorised"]:
        lines.append("Class: irreversible, pre-authorised. The project acts on the default now, "
                     "on the owner's earlier words (an answer still wins):")
        lines.append(f'  "{block["preauthorised"]}"')
    else:
        lines.append("Class: irreversible. Silence never moves this; it waits for an answer.")
    lines.append(f"Meanwhile: {block['meanwhile']}")
    if block.get("ref"):
        lines.append(f"Ref: {block['ref']}")
    lines += ["", f"Replies go to project {project}: label owner-delivered when Telegram accepted "
              "the message, owner-answer when the owner chooses (see the cross-project-mail "
              "reference owner-decision-relay.md).", "",
              "```owner_decision.v1", json.dumps(block, ensure_ascii=False), "```"]
    return subject, "\n".join(lines)


def _err(msg: str) -> int:
    print(f"owner_watch: {msg}", file=sys.stderr)
    return 2


def _unsafe_text(args) -> Optional[str]:
    """Name of the first ask field holding a newline or a triple backtick, which could forge a
    second fenced block ahead of the real one."""
    fields = [("--question", args.question), ("--meanwhile", args.meanwhile), ("--ref", args.ref),
              ("--preauthorised", args.preauthorised)] + [("--option", o) for o in (args.option or [])]
    for name, value in fields:
        if value is not None and ("\n" in value or "\r" in value or "```" in value):
            return name
    return None


def cmd_ask(args) -> int:
    bad = _unsafe_text(args)
    if bad:
        return _err(f"{bad} must be one line with no triple backtick (```)")
    question = (args.question or "").strip()
    if not question or len(question) > TEXT_CAP:
        return _err(f"--question must be 1-{TEXT_CAP} characters")
    opts = [o.strip() for o in (args.option or [])]
    if not MIN_OPTIONS <= len(opts) <= MAX_OPTIONS:
        return _err(f"give {MIN_OPTIONS} to {MAX_OPTIONS} --option values (got {len(opts)})")
    for o in opts:
        if not o or len(o) > OPTION_CAP:
            return _err(f"each --option must be 1-{OPTION_CAP} characters (a Telegram button): {o!r}")
    if not 1 <= args.default <= len(opts):
        return _err(f"--default is a 1-based option index, 1..{len(opts)}")
    meanwhile = (args.meanwhile or "").strip()
    if not meanwhile or len(meanwhile) > TEXT_CAP:
        return _err(f"--meanwhile must be 1-{TEXT_CAP} characters")
    pre = args.preauthorised
    if pre is not None:
        pre = pre.strip()
        if not pre or len(pre) > TEXT_CAP:
            return _err(f"--preauthorised needs the owner's quote, 1-{TEXT_CAP} characters")
    ref = (args.ref or "").strip()
    if len(ref) > SUBJECT_CAP:
        return _err(f"--ref must be at most {SUBJECT_CAP} characters")

    project = args.project or detect_project()
    if not project or not PROJECT_PAT.match(project):
        return _err("cannot determine the project; pass --project (a cpmail slug [a-z0-9_-])")
    ask_id = args.id or default_id(project, question)
    if not ID_PAT.match(ask_id):
        return _err("--id must match [A-Za-z0-9._-]{1,64}")
    now = now_utc()

    block = {
        "id": ask_id, "project": project, "question": question, "options": opts,
        "default_index": args.default, "class": "reversible" if args.reversible else "irreversible",
        "preauthorised": pre, "meanwhile": meanwhile, "ref": ref or None,
        "asked_at": iso(now), "reply_to": project,
    }
    subject, body = build_message(block)

    if args.dry_run:
        print(f"[dry-run] to {RELAY_PROJECT}, label {LABEL_ASK}, dedupe key "
              f"{LABEL_ASK}:{project}:{ask_id}; nothing sent, nothing written")
        print(f"Subject: {subject}\n")
        print(body)
        return 0

    existing = fold(ledger_rows()).get((project, ask_id))
    if existing is not None:
        state, reason = ask_state(existing, now)
        print(f"already sent: {ask_id} ({state}: {reason})")
        print(f"relayed:{ask_id}")
        return 0

    argv = cpmail_argv() + ["send", "--to", RELAY_PROJECT, "--subject", subject,
                            "--label", LABEL_ASK, "--dedupe-key", f"{LABEL_ASK}:{project}:{ask_id}",
                            "--source-type", "ai_summary", "--from-project", project]
    try:
        cp = subprocess.run(argv, input=body, capture_output=True, text=True,
                            encoding="utf-8", errors="replace", timeout=60)
    except (OSError, subprocess.SubprocessError) as e:
        print(f"owner_watch: cpmail send failed: {e}; nothing recorded", file=sys.stderr)
        return 1
    dedupe = False
    if cp.returncode == 0:
        out = (cp.stdout or "").strip().splitlines()
        msg_id = out[-1].strip() if out else None
    elif cp.returncode == 4:
        m = re.search(r"unacked message (\S+)", cp.stderr or "")
        msg_id, dedupe = (m.group(1) if m else None), True
    else:
        sys.stderr.write(cp.stderr or "")
        print(f"owner_watch: cpmail send exited {cp.returncode}; nothing recorded", file=sys.stderr)
        return 1
    append_rows([{"event": "asked", "id": ask_id, "project": project, "class": block["class"],
                  "preauthorised": pre, "default_index": args.default, "options": opts,
                  "question": question, "asked_at": block["asked_at"], "msg_id": msg_id,
                  "dedupe": dedupe, "at": iso(now)}])
    print(f"sent: {ask_id} ({msg_id or 'existing message'}{', already in mailbox' if dedupe else ''})")
    print(f"relayed:{ask_id}")
    return 0


# ------------------------------------------------------------------ status
def cmd_status(args) -> int:
    now = now_utc()
    asks = fold(ledger_rows())
    project = args.project or detect_project()
    if project is None:
        return _err("cannot determine the project (cpmail _detect-project failed); pass --project NAME")
    if args.ask_id:
        keys = [k for k in asks if k[1] == args.ask_id and k[0] == project]
    else:
        keys = [k for k in asks if k[0] == project]
    asks, problems = refresh({k[0] for k in keys}, now)
    out = []
    for k in sorted(keys):
        rec = asks[k]
        state, reason = ask_state(rec, now)
        out.append({"id": rec["id"], "project": rec["project"], "state": state, "reason": reason,
                    "class": rec["class"], "preauthorised": bool(rec["preauthorised"]),
                    "answer_index": rec["answer_index"], "default_index": rec["default_index"],
                    "question": rec["question"]})
    if args.json:
        print(json.dumps({"asks": out, "problems": problems}, indent=2, ensure_ascii=False))
    else:
        for p in problems:
            print(f"note: {p}")
        if not out:
            print("no asks recorded" + (f" for {args.ask_id}" if args.ask_id else ""))
        for o in out:
            print(f"{o['id']}  {o['state']:<15} {o['class']:<12} {o['reason']} -- {o['question'][:80]}")
    if args.ask_id:
        if not out:
            return 1
        return 0 if out[0]["state"] in ("answered", "default-allowed") else 1
    return 0


# ------------------------------------------------------------------ check
def _git(root: Path, *argv: str) -> Optional[subprocess.CompletedProcess]:
    if shutil.which("git") is None:
        return None
    try:
        return subprocess.run(["git", "-C", str(root), *argv], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None


HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


class DiffError(Exception):
    pass


def head_is_unborn(root: Path) -> bool:
    """True only when the repository verifiably has no commit yet."""
    head = _git(root, "rev-parse", "--verify", "--quiet", "HEAD")
    gitdir = _git(root, "rev-parse", "--git-dir")
    sym = _git(root, "symbolic-ref", "-q", "HEAD")
    return (head is not None and head.returncode != 0 and gitdir is not None
            and gitdir.returncode == 0 and sym is not None and sym.returncode == 0)


def added_lines(root: Path, rel: str, base: str) -> list[tuple[int, str]]:
    """(line number, text) of lines added in rel versus base. Raises DiffError if git cannot say."""
    path = root / rel
    tracked = _git(root, "ls-files", "--error-unmatch", "--", rel)
    if tracked is None:
        raise DiffError(f"git ls-files failed for {rel}")
    if tracked.returncode != 0:
        if not path.is_file():
            return []
        return list(enumerate(read_lines(path), 1))     # untracked: wholly added
    if base == "HEAD" and head_is_unborn(root):
        return list(enumerate(read_lines(path), 1)) if path.is_file() else []
    cp = _git(root, "diff", "--no-color", "--no-ext-diff", "--text", "--no-textconv", "-U0",
              base, "--", rel)
    if cp is None or cp.returncode != 0:
        why = "timed out or could not run" if cp is None else (cp.stderr or "").strip()[:200]
        raise DiffError(f"git diff of {rel} against {base} failed: {why}")
    out, lineno, in_hunk = [], 0, False
    for line in cp.stdout.splitlines():
        if line.startswith("diff --git "):
            in_hunk = False
            continue
        m = HUNK.match(line)
        if m:
            lineno, in_hunk = int(m.group(1)), True
            continue
        if not in_hunk:
            continue           # file-section headers (---/+++ and the rest) come before the first @@
        if line.startswith("+"):
            out.append((lineno, line[1:]))
            lineno += 1
    return out


def read_lines(path: Path) -> list[str]:
    try:
        return path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []


def marker_ok(line: str, ids: set) -> bool:
    for m in RELAYED.finditer(line):
        if m.group(1) in ids:
            return True
    for m in NO_RELAY.finditer(line):
        if (m.group(1) or "").strip():
            return True
    return False


def unmarked_whole_file(root: Path, rels, ids: set) -> int:
    n = 0
    for rel in rels:
        for line in read_lines(root / rel):
            if OWNER_WAIT.search(line) and not marker_ok(line, ids):
                n += 1
    return n


def cmd_check(args) -> int:
    root = Path(args.project_root or os.getcwd()).resolve()
    rels = list(WATCHED_FILES) + [f for f in (args.file or []) if f not in WATCHED_FILES]
    project = args.project or detect_project(str(root))
    ids = ledger_ids(project) if project else set()     # no project known: no relayed: id is trusted
    inside = _git(root, "rev-parse", "--is-inside-work-tree")
    if inside is None or inside.returncode != 0 or inside.stdout.strip() != "true":
        n = unmarked_whole_file(root, rels, ids)
        print(f"check unavailable: {root} is not a git work tree (or git is missing); advisory only")
        print(f"advisory: {n} owner-wait line(s) in the watched files carry no marker (not gating)")
        return 0
    base = args.since or "HEAD"
    if args.since:
        ok = _git(root, "rev-parse", "--verify", "--quiet", f"{args.since}^{{commit}}")
        if ok is None or ok.returncode != 0:
            return _err(f"--since {args.since!r} is not a commit in {root}")
    failing, added_keys = [], set()
    for rel in rels:
        try:
            added = added_lines(root, rel, base)
        except DiffError as e:
            return _err(f"check cannot run: {e}")
        for lineno, text in added:
            added_keys.add((rel, text))
            if OWNER_WAIT.search(text) and not marker_ok(text, ids):
                failing.append((rel, lineno, text))
    advisory = 0
    for rel in rels:
        for text in read_lines(root / rel):
            if (rel, text) in added_keys:
                continue
            if OWNER_WAIT.search(text) and not marker_ok(text, ids):
                advisory += 1
    if advisory:
        print(f"advisory: {advisory} existing owner-wait line(s) without a marker "
              "(phrase match over old prose; not gating)")
    if not failing:
        print("check: no unsent owner decision in the added lines")
        return 0
    script = Path(__file__).resolve()
    print(f"check: {len(failing)} added owner-wait line(s) without relayed:<id> or no-relay: <reason>")
    if not project:
        print("  the project could not be detected, so no relayed:<id> is accepted; re-run with "
              "--project NAME, or mark the line no-relay: <reason>")
    for rel, lineno, text in failing:
        q = re.sub(r"^[\s>*+\-#\[\]xX0-9.]*", "", text).strip()[:200].replace('"', "'")
        print(f"  {rel}:{lineno}: {text.strip()[:160]}")
        print(f'    send: python3 {script} ask --question "{q}" --option "..." --option "..." '
              '--default 1 --meanwhile "..." [--reversible]')
        print("    then put the printed relayed:<id> on the line, or mark it no-relay: <reason>")
    return 1


# ------------------------------------------------------------------ beat
def job_file(job: str) -> Path:
    return jobs_dir() / f"{job}.json"


def load_job(job: str) -> Optional[dict]:
    data = read_json(job_file(job), None)
    return data if isinstance(data, dict) else None


def cmd_beat(args, command: list[str]) -> int:
    if not JOB_PAT.match(args.job or ""):
        return _err("--job must match [A-Za-z0-9._-]{1,64}")
    if args.every is not None and every_seconds(args.every) is None:
        return _err("--every must look like 1h, 1d or 7d")
    now = now_utc()
    job = load_job(args.job)
    if args.declare:
        if command:
            return _err("--declare takes no command")
        if args.every is None:
            return _err("--declare needs --every")
        job = job or {"job": args.job, "declared_at": iso(now), "last_start": None,
                      "last_end": None, "last_rc": None, "runs": 0}
        job["every"] = args.every
        if args.project:
            job["project"] = args.project
        atomic_write(job_file(args.job), json.dumps(job, indent=2, sort_keys=True) + "\n")
        print(f"declared {args.job} every {args.every}")
        return 0
    if not command:
        return _err("give --declare, or the command to run after --")
    if job is None:
        job = {"job": args.job, "declared_at": iso(now), "every": args.every or DEFAULT_EVERY,
               "last_start": None, "last_end": None, "last_rc": None, "runs": 0}
    elif args.every:
        job["every"] = args.every
    if args.project:
        job["project"] = args.project
    job["last_start"] = iso(now)
    job["running"] = True
    atomic_write(job_file(args.job), json.dumps(job, indent=2, sort_keys=True) + "\n")
    try:
        rc = subprocess.call(command)
        if rc < 0:
            rc = 128 - rc      # killed by signal n (POSIX): report 128 + n, as a shell does
    except OSError as e:
        print(f"owner_watch: cannot run {command[0]!r}: {e}", file=sys.stderr)
        rc = 127
    job = load_job(args.job) or job
    job["last_end"] = iso(now_utc())
    job["last_rc"] = rc
    job["running"] = False
    job["runs"] = int(job.get("runs") or 0) + 1
    atomic_write(job_file(args.job), json.dumps(job, indent=2, sort_keys=True) + "\n")
    return rc


# ------------------------------------------------------------------ scan
def read_projects(problems: list[str]) -> list[Path]:
    path = config_dir() / "projects.txt"
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        problems.append(f"projects.txt missing ({path}); no project files scanned")
        return []
    except (OSError, UnicodeDecodeError) as e:
        problems.append(f"projects.txt unreadable: {type(e).__name__}")
        return []
    roots = []
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            try:
                roots.append(Path(line).expanduser())
            except (RuntimeError, OSError, KeyError) as e:
                problems.append(f"projects.txt entry cannot be expanded: {type(e).__name__}")
    return roots


def ask_findings(asks: dict, now: _dt.datetime) -> list[dict]:
    out = []
    for rec in asks.values():
        if rec.get("answer_index"):
            continue
        q = " ".join((rec.get("question") or "").split())[:80]
        delivered = parse_time(rec.get("delivered_at"))
        if delivered is None:
            asked_age = age_s(now, parse_time(rec.get("asked_at")))
            if asked_age is None or asked_age < UNDELIVERED_AFTER_S:
                continue
            out.append({"fingerprint": f"ask-undelivered:{rec['project']}:{rec['id']}",
                        "kind": "relay-not-picked-up", "project": rec["project"],
                        "age_s": asked_age, "cooldown_s": ASK_COOLDOWN_S, "due": True,
                        "detail": f"ask {rec['id']} not confirmed delivered: {q}"})
            continue
        if rec.get("class") == "reversible" or rec.get("preauthorised"):
            continue           # acting on its default already; no reminder
        d_age = age_s(now, delivered)
        out.append({"fingerprint": f"ask-waiting:{rec['project']}:{rec['id']}",
                    "kind": "ask-unanswered", "project": rec["project"], "age_s": d_age,
                    "cooldown_s": ASK_COOLDOWN_S, "due": d_age >= ASK_COOLDOWN_S,
                    "detail": f"ask {rec['id']} unanswered (irreversible, waits for an answer): {q}"})
    return out


def job_findings(now: _dt.datetime, problems: list[str]) -> list[dict]:
    out = []
    try:
        files = sorted(jobs_dir().glob("*.json"))
    except OSError:
        files = []
    for f in files:
        job = read_json(f, None)
        if not isinstance(job, dict) or not JOB_PAT.match(str(job.get("job") or "")):
            problems.append(f"job file unreadable: {f.name}")
            continue
        name, every = job["job"], every_seconds(job.get("every") or "") or every_seconds(DEFAULT_EVERY)
        base = {"project": job.get("project"), "cooldown_s": JOB_COOLDOWN_S, "due": True}
        last_end = parse_time(job.get("last_end"))
        last_start = parse_time(job.get("last_start"))
        if last_start is None and last_end is None:
            a = age_s(now, parse_time(job.get("declared_at")))
            if a is not None and a >= every:
                out.append({**base, "fingerprint": f"job-never-ran:{name}", "kind": "job-never-ran",
                            "age_s": a, "detail": f"job {name} declared {human_age(a)} ago, never ran"})
            continue
        rc = job.get("last_rc")
        if isinstance(rc, int) and rc != 0 and not job.get("running"):
            a = age_s(now, last_end)
            out.append({**base, "fingerprint": f"job-failed:{name}", "kind": "job-failed",
                        "age_s": a, "detail": f"job {name} last run exited {rc} ({human_age(a)} ago)"})
        last = last_end or last_start
        a = age_s(now, last)
        if a is not None and a > 2 * every:
            out.append({**base, "fingerprint": f"job-stale:{name}", "kind": "job-stale",
                        "age_s": a, "detail": f"job {name} last ran {human_age(a)} ago "
                        f"(every {job.get('every') or DEFAULT_EVERY})"})
    return out


def project_findings(roots: list[Path], ids: set, problems: list[str]) -> list[dict]:
    out = []
    for root in roots:
        if not root.is_dir():
            problems.append(f"listed project path does not exist: {root}")
            continue
        try:
            n = unmarked_whole_file(root, WATCHED_FILES, ids)
        except Exception as e:  # noqa: BLE001
            problems.append(f"cannot read project files under {root}: {type(e).__name__}")
            continue
        if n:
            out.append({"fingerprint": f"possible-unsent:{root}", "kind": "possible-unsent-decisions",
                        "project": root.name, "age_s": None, "cooldown_s": ASK_COOLDOWN_S,
                        "due": True, "detail": f"{root.name}: {n} possible unsent decision(s) "
                        "(owner-wait lines without a marker; phrase match, advisory)"})
    return out


def cmd_scan(args) -> int:
    now = now_utc(args.now)
    problems: list[str] = []
    open_projects = {k[0] for k, v in fold(ledger_rows()).items() if not v.get("answer_index")}
    asks, intake_problems = refresh(open_projects, now)
    problems += intake_problems
    findings = ask_findings(asks, now) + job_findings(now, problems)
    findings += project_findings(read_projects(problems), ledger_ids(), problems)

    alerts_path = state_dir() / "alerts.json"
    alerts = read_json(alerts_path, {})
    if not isinstance(alerts, dict):
        alerts = {}
    current = {f["fingerprint"] for f in findings}
    alerts = {k: v for k, v in alerts.items() if k in current}   # a cleared condition re-arms
    due = []
    for f in findings:
        last = parse_time(alerts.get(f["fingerprint"]))
        if f["due"] and (last is None or (now - last).total_seconds() >= f["cooldown_s"]):
            due.append(f)
    lines = []
    for f in due[:DIGEST_CAP if len(due) <= DIGEST_CAP else DIGEST_CAP - 1]:
        lines.append(f"[owner-watch] {f['detail']}")
        alerts[f["fingerprint"]] = iso(now)
    if len(due) > DIGEST_CAP:
        lines.append(f"[owner-watch] ... and {len(due) - (DIGEST_CAP - 1)} more (see report.json)")

    report = {"schema": REPORT_SCHEMA, "generated_at": iso(now),
              "findings": [{k: v for k, v in f.items() if k != "cooldown_s"} for f in findings],
              "problems": problems}
    try:
        sd = state_dir()
        atomic_write(sd / "report.json", json.dumps(report, indent=2, ensure_ascii=False) + "\n")
        atomic_write(sd / "digest.txt", "".join(line + "\n" for line in lines))
        atomic_write(alerts_path, json.dumps(alerts, indent=2, sort_keys=True) + "\n")
    except OSError as e:
        print(f"owner_watch: cannot write scan outputs: {e}", file=sys.stderr)
        return 1
    print(f"scan: {len(findings)} finding(s), {len(lines)} digest line(s), {len(problems)} problem(s)")
    return 0


# ------------------------------------------------------------------ CLI
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="owner_watch.py", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("ask", help="send one owner decision to ops_relay")
    s.add_argument("--question", required=True)
    s.add_argument("--option", action="append")
    s.add_argument("--default", type=int, required=True, help="1-based option index")
    s.add_argument("--meanwhile", required=True, help="what the project carries on with")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--reversible", action="store_true")
    g.add_argument("--preauthorised", default=None, metavar="QUOTE",
                   help="the owner's own earlier words authorising this fallback")
    s.add_argument("--project", default=None)
    s.add_argument("--ref", default=None)
    s.add_argument("--id", default=None)
    s.add_argument("--dry-run", action="store_true")

    s = sub.add_parser("status", help="what may the project do now")
    s.add_argument("ask_id", nargs="?", default=None)
    s.add_argument("--project", default=None)
    s.add_argument("--json", action="store_true")

    s = sub.add_parser("check", help="close-out gate over added owner-wait lines")
    s.add_argument("--project-root", default=None)
    s.add_argument("--project", default=None, help="cpmail project whose ledger ids are accepted")
    s.add_argument("--since", default=None, metavar="REV")
    s.add_argument("--file", action="append", default=[])

    s = sub.add_parser("beat", help="heartbeat for a scheduled job: --declare, or -- CMD ARGS")
    s.add_argument("--declare", action="store_true")
    s.add_argument("--job", required=True)
    s.add_argument("--every", default=None)
    s.add_argument("--project", default=None)

    s = sub.add_parser("scan", help="hourly model-free pass; writes report.json and digest.txt")
    s.add_argument("--now", default=None, help="ISO 8601 time to scan as (tests)")
    return p


def main(argv: Optional[list[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    command: list[str] = []
    if argv and argv[0] == "beat" and "--" in argv:
        i = argv.index("--")
        argv, command = argv[:i], argv[i + 1:]
    args = build_parser().parse_args(argv)
    if args.cmd == "ask":
        return cmd_ask(args)
    if args.cmd == "status":
        return cmd_status(args)
    if args.cmd == "check":
        return cmd_check(args)
    if args.cmd == "beat":
        return cmd_beat(args, command)
    return cmd_scan(args)


if __name__ == "__main__":
    raise SystemExit(run_cli(main))
