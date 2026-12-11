#!/usr/bin/env python3
"""usage_report.py — session telemetry and the Fable usage guard (no model in the loop).

Counts, from Claude Code's local transcripts, how much output the main sessions and the
spawned agents produced per model, which skills were invoked and which agents ran, and
writes a small summary that the SessionStart digest (`memory_primer.py`) reads.

    usage_report.py --refresh                 # parse changed transcripts, write cache.json + summary.json
    usage_report.py [--project SLUG | --all] [--json]   # report from the cache (default: cwd's project)
    usage_report.py --unused [--json]         # installed skills with zero calls in 30 days

Scheduling (NOT installed by install.py; add it to your own crontab):

    17 * * * * python3 ~/.claude/skills/_meta/usage_report.py --refresh

Privacy: only counts, token numbers, model ids, skill names, agent types, project slugs and
dates leave the parser. Message text, prompts, descriptions and skill `args` are never stored
or printed; names that do not look like identifiers are stored as `other`.

Window: the last 7 COMPLETED UTC calendar days, bucketed by the UTC date of `timestamp`.
Design: docs/plans/2026-12-08-session-telemetry-and-fable-guard-design.md. Stdlib only.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

CACHE_SCHEMA = "usage-cache.v2"   # v2: hashed ids, meta in the key
SUMMARY_SCHEMA = "usage-summary.v1"
REPORT_SCHEMA = "usage-report.v1"

WINDOW_DAYS = 7
SCAN_DAYS = 30
SUMMARY_MAX_AGE_S = 24 * 3600
SUMMARY_MAX_BYTES = 64 * 1024
SHARE_LIMIT = 0.40            # Fable share above which the delegate advice shows (v1: hardcoded)
SHARE_MIN_TOTAL = 100_000     # ... and only when total output in the window is at least this

ADVICE_DELEGATE = "Delegate coding and general work to Opus or Sonnet spawns."
ADVICE_WEEKLY = ("Fable output {n}k over your limit {l}k this week: "
                 "consider /model opus for this session.")
RULE_FABLE = ("Fable session: route and arbitrate; give coding and general work to Opus or "
              "Sonnet spawns (smart-config tiers); never spawn Fable.")
RULE_UNKNOWN = ("If this session runs on Fable: route and arbitrate; give coding and general "
                "work to Opus or Sonnet spawns; never spawn Fable.")
NO_DATA = "usage: no recent data (run usage_report.py --refresh)"

# A line is parsed only if it looks like an assistant record; spaces around the colon allowed.
_ASSISTANT_RE = re.compile(rb'"type"\s*:\s*"assistant"')
# Anything we store as a name must look like an identifier; everything else becomes "other".
_NAME_RE = re.compile(r"[A-Za-z0-9_.:@/\-]{1,80}")   # used with fullmatch


# ---------------------------------------------------------------- paths


def default_claude_home() -> Path:
    return Path.home() / ".claude"


def default_state_dir(claude_home: Path) -> Path:
    return claude_home / "state" / "usage"


def project_slug(cwd: Path) -> str:
    # Same derivation as memory_primer._project_slug (Claude Code's project-dir naming).
    return re.sub(r"[^a-zA-Z0-9]+", "-", str(cwd))


# ---------------------------------------------------------------- helpers


def _safe_name(value, default: str) -> str:
    if not isinstance(value, str) or not value:
        return default
    return value if _NAME_RE.fullmatch(value) else "other"


def _int(v) -> int:
    return v if isinstance(v, int) and v >= 0 else 0


def _day_of(ts) -> str | None:
    if not isinstance(ts, str) or len(ts) < 10:
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).date().isoformat()


def family(model: str) -> str:
    m = (model or "").lower()
    for fam in ("fable", "opus", "sonnet", "haiku"):
        if fam in m:
            return fam
    return "other"


def window(now: datetime, days: int = WINDOW_DAYS) -> tuple[str, str]:
    """The last `days` completed UTC calendar days: (from, to) inclusive ISO dates."""
    today = now.astimezone(timezone.utc).date()
    return (today - timedelta(days=days)).isoformat(), (today - timedelta(days=1)).isoformat()


def _atomic_write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, sort_keys=True, separators=(",", ":"))
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _id_key(value: str) -> str:
    """A short hash of an id, so no free text can persist through an id field."""
    return hashlib.sha256(value.encode("utf-8", "backslashreplace")).hexdigest()[:20]


def _open_transcript(path: Path):
    """The ONE place a transcript is opened (tests count calls to it)."""
    return open(path, "rb")


# ---------------------------------------------------------------- parsing


def parse_transcript(path: Path, side: str) -> dict:
    """Parse one transcript into counts only. Never keeps text."""
    messages: dict[str, list] = {}     # message.id -> [day, model, in, out, cc, cr]
    tools: dict[str, list] = {}        # tool_use id -> [day, kind, name, model]
    anon = 0
    with _open_transcript(path) as fh:
        for raw in fh:
            if not _ASSISTANT_RE.search(raw):
                continue
            try:
                rec = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(rec, dict) or rec.get("type") != "assistant":
                continue
            msg = rec.get("message")
            if not isinstance(msg, dict):
                continue
            model = msg.get("model")
            if model == "<synthetic>":
                continue
            day = _day_of(rec.get("timestamp"))
            if day is None:
                continue
            mid = msg.get("id")
            usage = msg.get("usage")
            mkey = _id_key(mid) if isinstance(mid, str) and mid else None
            # Tokens need a valid model; tool calls are inspected on every assistant line.
            if isinstance(model, str) and mkey and isinstance(usage, dict) \
                    and mkey not in messages:
                messages[mkey] = [day, _safe_name(model, "other"),
                                 _int(usage.get("input_tokens")),
                                 _int(usage.get("output_tokens")),
                                 _int(usage.get("cache_creation_input_tokens")),
                                 _int(usage.get("cache_read_input_tokens"))]
            content = msg.get("content")
            if not isinstance(content, list):
                continue
            for block in content:
                if not isinstance(block, dict) or block.get("type") != "tool_use":
                    continue
                name = block.get("name")
                if name not in ("Skill", "Agent"):
                    continue
                inp = block.get("input") if isinstance(block.get("input"), dict) else {}
                tid = block.get("id")
                if not isinstance(tid, str) or not tid:
                    anon += 1
                    tid = f"{path}#anon-{anon}"     # unique per file, never shared
                tid = _id_key(tid)
                if tid in tools:
                    continue
                if name == "Skill":
                    tools[tid] = [day, "skill", _safe_name(inp.get("skill"), "other"), ""]
                else:
                    tools[tid] = [day, "agent", _safe_name(inp.get("subagent_type"), "general-purpose"),
                                  _safe_name(inp.get("model"), "default")]
    entry = {"side": side, "messages": messages, "tools": tools}
    if side == "agent":
        meta = path.with_name(path.name[: -len(".jsonl")] + ".meta.json")
        agent_type = "general-purpose"
        try:
            md = json.loads(meta.read_text(encoding="utf-8"))
            if isinstance(md, dict):
                agent_type = _safe_name(md.get("agentType"), "general-purpose")
        except (OSError, ValueError):
            pass
        out_by_model: dict[str, int] = {}
        for row in messages.values():
            out_by_model[row[1]] = out_by_model.get(row[1], 0) + row[3]
        served = max(sorted(out_by_model), key=lambda k: out_by_model[k]) if out_by_model else "unknown"
        entry["agent_type"] = agent_type
        entry["served_model"] = served
    return entry


def discover(claude_home: Path, now: datetime) -> dict[str, str]:
    """Transcript path -> side, for files modified in the last SCAN_DAYS days."""
    projects = claude_home / "projects"
    cutoff = now.timestamp() - SCAN_DAYS * 86400
    found: dict[str, str] = {}
    if not projects.is_dir():
        return found
    for pattern, side in (("*/*.jsonl", "main"), ("*/*/subagents/agent-*.jsonl", "agent")):
        for p in projects.glob(pattern):
            try:
                if p.is_file() and p.stat().st_mtime >= cutoff:
                    found[str(p)] = side
            except OSError:
                continue
    return found


def load_cache(state_dir: Path) -> dict:
    try:
        data = json.loads((state_dir / "cache.json").read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.get("schema") == CACHE_SCHEMA \
                and isinstance(data.get("files"), dict):
            return data
    except (OSError, ValueError):
        pass
    return {"schema": CACHE_SCHEMA, "files": {}}


def _meta_sig(transcript: Path, side: str):
    """[size, mtime_ns] of an agent's .meta.json, None if absent (part of the cache key)."""
    if side != "agent":
        return None
    try:
        st = transcript.with_name(transcript.name[: -len(".jsonl")] + ".meta.json").stat()
        return [st.st_size, st.st_mtime_ns]
    except OSError:
        return None


def refresh(claude_home: Path, state_dir: Path, now: datetime) -> dict:
    """Parse changed transcripts, then write cache.json and summary.json (atomically, at the end)."""
    old = load_cache(state_dir)["files"]
    files: dict[str, dict] = {}
    parsed = 0
    for path, side in sorted(discover(claude_home, now).items()):
        p = Path(path)
        try:
            st = p.stat()
        except OSError:
            continue
        prev = old.get(path)
        meta = _meta_sig(p, side)
        if isinstance(prev, dict) and prev.get("size") == st.st_size \
                and prev.get("mtime_ns") == st.st_mtime_ns and prev.get("side") == side \
                and prev.get("meta") == meta:
            files[path] = prev
            continue
        try:
            entry = parse_transcript(p, side)
        except OSError:
            continue
        entry["size"], entry["mtime_ns"], entry["meta"] = st.st_size, st.st_mtime_ns, meta
        entry["project"] = p.relative_to(claude_home / "projects").parts[0]
        files[path] = entry
        parsed += 1
    cache = {"schema": CACHE_SCHEMA, "generated_at": now.isoformat(), "files": files}
    summary = build_summary(cache, now, load_config(state_dir))
    _atomic_write_json(state_dir / "cache.json", cache)
    _atomic_write_json(state_dir / "summary.json", summary)
    return {"files": len(files), "parsed": parsed, "summary": summary}


# ---------------------------------------------------------------- aggregation


def aggregate(cache: dict, frm: str, to: str, project: str | None = None) -> dict:
    """Totals over [frm, to] (inclusive), each message.id and tool_use id counted once."""
    seen_msg: set[str] = set()
    seen_tool: set[str] = set()
    tokens = {"main": {}, "agent": {}}
    skills: dict[str, int] = {}
    agent_calls: dict[str, int] = {}
    agents_run: dict[str, int] = {}
    for path in sorted(cache.get("files", {})):
        e = cache["files"][path]
        if project is not None and e.get("project") != project:
            continue
        side = e.get("side", "main")
        in_window = False
        for mid, row in sorted(e.get("messages", {}).items()):
            day, model, i, o, cc, cr = row
            if not (frm <= day <= to):
                continue
            in_window = True
            if mid in seen_msg:
                continue
            seen_msg.add(mid)
            t = tokens[side].setdefault(model, {"input": 0, "output": 0,
                                                "cache_creation": 0, "cache_read": 0})
            t["input"] += i
            t["output"] += o
            t["cache_creation"] += cc
            t["cache_read"] += cr
        for tid, (day, kind, name, model) in sorted(e.get("tools", {}).items()):
            if not (frm <= day <= to) or tid in seen_tool:
                continue
            seen_tool.add(tid)
            if kind == "skill":
                skills[name] = skills.get(name, 0) + 1
            else:
                key = f"{name} ({model})"
                agent_calls[key] = agent_calls.get(key, 0) + 1
        if side == "agent" and in_window:
            key = f"{e.get('agent_type', 'general-purpose')} ({e.get('served_model', 'unknown')})"
            agents_run[key] = agents_run.get(key, 0) + 1
    return {"tokens": tokens, "skills": skills, "agent_calls": agent_calls,
            "agents_run": agents_run}


def _out_by_family(tok: dict) -> dict[str, int]:
    out: dict[str, int] = {}
    for model, t in tok.items():
        f = family(model)
        out[f] = out.get(f, 0) + t["output"]
    return out


def load_config(state_dir: Path) -> dict:
    try:
        data = json.loads((state_dir / "config.json").read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def guard_advice(fable_share: float, total_output: int, fable_weekly: int,
                 limit) -> list[str]:
    share_hit = fable_share > SHARE_LIMIT and total_output >= SHARE_MIN_TOTAL
    weekly_hit = isinstance(limit, (int, float)) and not isinstance(limit, bool) \
        and limit > 0 and fable_weekly > limit
    lines = [ADVICE_DELEGATE] if share_hit else []
    if weekly_hit:
        lines.append(ADVICE_WEEKLY.format(n=round(fable_weekly / 1000), l=round(limit / 1000)))
    return lines


def build_summary(cache: dict, now: datetime, config: dict) -> dict:
    frm, to = window(now)
    agg = aggregate(cache, frm, to)
    main_out = _out_by_family(agg["tokens"]["main"])
    agent_out = _out_by_family(agg["tokens"]["agent"])
    total = sum(main_out.values()) + sum(agent_out.values())
    fable_weekly = main_out.get("fable", 0)
    share = (fable_weekly / total) if total else 0.0
    limit = config.get("fable_weekly_output_limit")
    top = sorted(agg["skills"].items(), key=lambda kv: (-kv[1], kv[0]))[:3]
    return {
        "schema": SUMMARY_SCHEMA,
        "generated_at": now.isoformat(),
        "window": {"from": frm, "to": to},
        "main_tokens_by_model": agg["tokens"]["main"],
        "agent_tokens_by_model": agg["tokens"]["agent"],
        "main_output_by_family": main_out,
        "agent_output_by_family": agent_out,
        "agents": {"count": sum(agg["agents_run"].values()), "by_type_model": agg["agents_run"]},
        "top_skills": [name for name, _ in top],
        "fable_share": round(share, 4),
        "total_output": total,
        "fable_weekly_output": fable_weekly,
        "fable_weekly_output_limit": limit if isinstance(limit, (int, float))
        and not isinstance(limit, bool) else None,
        "advice": guard_advice(share, total, fable_weekly, limit),
    }


# ---------------------------------------------------------------- SessionStart segment


def model_kind(model) -> str:
    """'fable' | 'other' | 'unknown' from a SessionStart payload's `model` value."""
    if isinstance(model, dict):
        model = model.get("id") or model.get("display_name")
    if not isinstance(model, str) or not model.strip():
        return "unknown"
    return "fable" if "fable" in model.lower() else "other"


def _k(n: int) -> str:
    return f"{round(n / 1000)}k"


def _str_list(v) -> bool:
    return isinstance(v, list) and all(isinstance(x, str) for x in v)


def _load_summary(path: Path) -> dict:
    """summary.json, validated: a regular file (never a FIFO or directory), at most
    SUMMARY_MAX_BYTES, the right schema, and list-of-string `advice` / `top_skills`."""
    st = path.stat()                      # stat never blocks on a FIFO; open would
    if not stat.S_ISREG(st.st_mode) or st.st_size > SUMMARY_MAX_BYTES:
        raise ValueError("not a small regular file")
    with open(path, "rb") as fh:
        raw = fh.read(SUMMARY_MAX_BYTES + 1)
    if len(raw) > SUMMARY_MAX_BYTES:
        raise ValueError("too large")
    s = json.loads(raw.decode("utf-8"))
    if not isinstance(s, dict) or s.get("schema") != SUMMARY_SCHEMA:
        raise ValueError("schema")
    if not (_str_list(s.get("advice")) and _str_list(s.get("top_skills"))):
        raise ValueError("advice/top_skills")
    return s


def session_segment(summary_path: Path, model=None, now: datetime | None = None) -> list[str]:
    """Lines for the SessionStart digest. Reads summary.json only; never raises."""
    kind = model_kind(model)
    rule = {"fable": [RULE_FABLE], "unknown": [RULE_UNKNOWN]}.get(kind, [])
    now = now or datetime.now(timezone.utc)
    try:
        s = _load_summary(Path(summary_path))
        gen = datetime.fromisoformat(s["generated_at"])
        if gen.tzinfo is None:
            gen = gen.replace(tzinfo=timezone.utc)
        age = (now - gen).total_seconds()
        if age < 0 or age > SUMMARY_MAX_AGE_S:
            raise ValueError("stale")
        mo, ao = s["main_output_by_family"], s["agent_output_by_family"]
        age_txt = f"{int(age // 3600)}h" if age >= 3600 else f"{int(age // 60)}m"
        top = ", ".join(s["top_skills"]) or "none"
        line = (f"📊 Usage {s['window']['from']}..{s['window']['to']} UTC, all projects "
                f"(as of {age_txt} ago): main {_k(mo.get('fable', 0))} Fable / "
                f"{_k(mo.get('opus', 0))} Opus / {_k(mo.get('sonnet', 0))} Sonnet · "
                f"agents {s['agents']['count']} ({_k(ao.get('opus', 0))} Opus, "
                f"{_k(ao.get('sonnet', 0))} Sonnet) · Fable share "
                f"{round(100 * s['fable_share'])}% · top skills {top}")
        advice = [] if kind == "other" else [f"⚠  {a}" for a in s["advice"]]
        return [line] + advice + rule
    except Exception:  # noqa: BLE001 — missing, unreadable, malformed or stale
        return [NO_DATA] + rule


# ---------------------------------------------------------------- reports


def _render_tokens(tok: dict) -> list[str]:
    if not tok:
        return ["    (none)"]
    rows = []
    for model, t in sorted(tok.items(), key=lambda kv: -kv[1]["output"]):
        rows.append(f"    {model:<28} out {t['output']:>10,}  in {t['input']:>9,}  "
                    f"cache-write {t['cache_creation']:>11,}  cache-read {t['cache_read']:>13,}")
    return rows


def _render_counts(d: dict) -> list[str]:
    if not d:
        return ["    (none)"]
    return [f"    {n:>5}  {k}" for k, n in sorted(d.items(), key=lambda kv: (-kv[1], kv[0]))]


def build_report(cache: dict, now: datetime, project: str | None) -> dict:
    frm, to = window(now)
    agg = aggregate(cache, frm, to, project)
    return {"schema": REPORT_SCHEMA, "window": {"from": frm, "to": to},
            "scope": project if project is not None else "all",
            "main_tokens_by_model": agg["tokens"]["main"],
            "agent_tokens_by_model": agg["tokens"]["agent"],
            "skills": agg["skills"], "agent_calls": agg["agent_calls"],
            "agents_run": agg["agents_run"]}


def render_report(rep: dict) -> str:
    out = [f"Usage {rep['window']['from']}..{rep['window']['to']} UTC — scope: {rep['scope']}",
           "  Main sessions, tokens by model:"] + _render_tokens(rep["main_tokens_by_model"])
    out += ["  Spawned agents, tokens by model:"] + _render_tokens(rep["agent_tokens_by_model"])
    out += ["  Skill calls:"] + _render_counts(rep["skills"])
    out += ["  Agent calls (subagent_type (model asked)):"] + _render_counts(rep["agent_calls"])
    out += ["  Agents run (type (served model)):"] + _render_counts(rep["agents_run"])
    return "\n".join(out)


def unused_skills(cache: dict, claude_home: Path, now: datetime) -> list[str]:
    frm, to = window(now, SCAN_DAYS)
    used = set(aggregate(cache, frm, to)["skills"])
    installed = sorted(p.parent.name for p in (claude_home / "skills").glob("*/SKILL.md"))
    return [s for s in installed if s not in used]


RETENTION_NOTE = ("Transcripts older than Claude Code's retention period (cleanupPeriodDays, "
                  "default 30) are not seen.")


# ---------------------------------------------------------------- CLI


def _parse_now(value: str | None) -> datetime:
    if not value:
        return datetime.now(timezone.utc)
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="Session telemetry and Fable usage guard (counts only, no model).",
        epilog="Crontab (not installed): 17 * * * * python3 "
               "~/.claude/skills/_meta/usage_report.py --refresh")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--refresh", action="store_true", help="parse changed transcripts")
    mode.add_argument("--unused", action="store_true", help="installed skills unused in 30 days")
    scope = ap.add_mutually_exclusive_group()
    scope.add_argument("--project", help="project slug, written --project=SLUG because slugs start with '-' (default: the cwd's)")
    scope.add_argument("--all", action="store_true", help="all projects")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--now", help="ISO time to use as 'now' (tests)")
    ap.add_argument("--claude-home", help="default ~/.claude")
    ap.add_argument("--state-dir", help="default <claude-home>/state/usage")
    a = ap.parse_args(argv)

    now = _parse_now(a.now)
    home = Path(a.claude_home).expanduser() if a.claude_home else default_claude_home()
    state = Path(a.state_dir).expanduser() if a.state_dir else default_state_dir(home)

    if a.refresh:
        t0 = time.perf_counter()
        res = refresh(home, state, now)
        took = time.perf_counter() - t0
        if a.json:
            print(json.dumps({"files": res["files"], "parsed": res["parsed"],
                              "seconds": round(took, 3)}))
        else:
            print(f"usage refresh: {res['files']} files, {res['parsed']} parsed, {took:.2f}s")
        return 0

    if not (state / "cache.json").is_file():
        print(NO_DATA, file=sys.stderr)
        return 1
    cache = load_cache(state)

    if a.unused:
        names = unused_skills(cache, home, now)
        if a.json:
            print(json.dumps({"unused": names, "days": SCAN_DAYS, "note": RETENTION_NOTE}))
        else:
            print(f"Installed skills with zero calls in the last {SCAN_DAYS} UTC days: {len(names)}")
            for n in names:
                print(f"  {n}")
            print(RETENTION_NOTE)
        return 0

    project = None if a.all else (a.project or project_slug(Path.cwd()))
    rep = build_report(cache, now, project)
    print(json.dumps(rep, sort_keys=True) if a.json else render_report(rep))
    return 0


if __name__ == "__main__":
    from portable_cli import run_cli
    raise SystemExit(run_cli(main))
