#!/usr/bin/env python3
"""memory_primer.py — SessionStart awareness digest (memory tiers + capabilities).

Prints one compact block every session so the agent starts FULLY AWARE of (a) which
memory tiers loaded — global always, per-project when inside a project — plus which
preference domains are populated, (b) the live capability surface (N skills ·
M agents · K gates), and (c) the stated preferences themselves, bounded (#408). Crash-proof and fast: any probe failure degrades to a partial
line, never a traceback (a hook must never break session start).

Invoked as a SessionStart hook:  python3 ~/.claude/skills/_meta/memory_primer.py --hook
"""
import json
import os
import re
import sys
import threading
from pathlib import Path

HOME = Path.home()
CLAUDE = HOME / ".claude"


def _count_memories(memdir: Path) -> int:
    if not memdir.is_dir():
        return 0
    return sum(1 for p in memdir.glob("*.md") if p.name != "MEMORY.md")


def _project_slug(cwd: Path) -> str:
    # Claude Code derives the project dir by replacing every non-alphanumeric run in
    # the absolute path with '-' (e.g. /home/u/code/my_repo -> -home-u-code-my-repo).
    # Match that exactly so the project memory is found.
    return re.sub(r"[^a-zA-Z0-9]+", "-", str(cwd))


def _pref_domains(store: Path) -> list[str]:
    out = []
    if store.is_dir():
        for p in sorted(store.glob("*.md")):
            try:
                txt = p.read_text(encoding="utf-8")
                m = re.match(r"^---\n(.*?)\n---", txt, re.DOTALL)
                keys = [l for l in (m.group(1).splitlines() if m else [])
                        if ":" in l and l.split(":")[0].strip() not in ("domain", "updated")
                        and l.split(":", 1)[1].strip()]
                if keys:
                    out.append(p.stem)
            except Exception:
                continue
    return out


#: Bounds on the preference lines the primer prints, so a long profile cannot crowd the session.
_PREF_MAX_ITEM_CHARS = 240
_PREF_MAX_TOTAL_CHARS = 2400
_PREF_MAX_PER_DOMAIN = 4

#: A `prefs.py set` history line in a profile body: "- <date>: set `key` = value (was: old)".
#: It records a change, not a preference: the key's CURRENT value is in the frontmatter.
_SET_EVENT = re.compile(r"^- [^:]*: set `[a-z0-9_]+` = ")


def _parse_profile(txt: str) -> "tuple[dict, str]":
    """Flat `key: value` frontmatter + body, parsed exactly as `prefs.py` `_parse` does, so the
    primer and `prefs.py load` agree on each key's current value."""
    fm: dict = {}
    body = txt
    m = re.match(r"^---\n(.*?)\n---\n?(.*)$", txt, re.DOTALL)
    if m:
        for line in m.group(1).splitlines():
            if ":" in line and not line.lstrip().startswith("#"):
                k, _, v = line.partition(":")
                fm[k.strip()] = v.strip()
        body = m.group(2)
    return fm, body


def _pref_lines(store: Path) -> list[str]:
    """The user's stated preferences (#408), at most `_PREF_MAX_PER_DOMAIN` lines per profile:
    each key's CURRENT value (the frontmatter, the same source `prefs.py load` reads), then the
    newest free-text `- ` notes. The `set` history lines are skipped, so a superseded value is
    never printed. Printing them here replaces the `prefs.py load <domain>` call the rules used
    to ask for, which sessions did not make."""
    items: list[str] = []
    if not store.is_dir():
        return []
    for p in sorted(store.glob("*.md")):
        try:
            txt = p.read_text(encoding="utf-8")
        except Exception:  # noqa: BLE001
            continue
        fm, body = _parse_profile(txt)
        current = [f"{k} = {v}" for k, v in sorted(fm.items())
                   if v and k not in ("domain", "updated")]
        notes = [line[2:].strip() for line in body.splitlines()
                 if line.startswith("- ") and not _SET_EVENT.match(line)]
        room = max(_PREF_MAX_PER_DOMAIN - len(current), 0)
        chosen = current[:_PREF_MAX_PER_DOMAIN] + (notes[-room:] if room else [])
        hidden = len(current) + len(notes) - len(chosen)
        items.extend(f"{p.stem}: {c}" for c in chosen)
        if hidden > 0:
            items.append(f"{p.stem}: (+{hidden} more: prefs.py show {p.stem})")
    out: list[str] = []
    used = 0
    for i, item in enumerate(items):
        if len(item) > _PREF_MAX_ITEM_CHARS:
            item = item[:_PREF_MAX_ITEM_CHARS - 1] + "…"
        if used + len(item) > _PREF_MAX_TOTAL_CHARS:
            out.append(f"   (+{len(items) - i} more: prefs.py show <domain>)")
            break
        out.append(f"   - {item}")
        used += len(item)
    if out:
        out.insert(0, "   Preferences the user stated (apply them; the live request overrides):")
    return out


def _counts() -> dict:
    c = {"skills": 0, "agents": 0, "gates": "?"}
    try:
        # A skill is a directory holding a SKILL.md. Counting bare directories
        # also counted `_meta/` (tooling, not a skill) and any stray `.pytest_cache/`,
        # which is how the digest came to report 218 for a library of 216.
        c["skills"] = sum(
            1 for p in (CLAUDE / "skills").glob("*/") if (p / "SKILL.md").is_file()
        )
    except Exception:
        pass
    try:
        c["agents"] = sum(1 for _ in (CLAUDE / "agents").glob("*.md"))
    except Exception:
        pass
    try:
        gp = CLAUDE / "skills" / "_meta" / "gates.py"
        if gp.is_file():
            names = set(re.findall(r"\bG_[A-Z][A-Z0-9_]+\b",
                                   gp.read_text(encoding="utf-8")))
            if names:
                c["gates"] = len(names)
    except Exception:
        pass
    return c


_PAYLOAD_MAX_BYTES = 64 * 1024


def _read_hook_payload(stream=None, timeout: float = 1.0) -> dict:
    """The SessionStart JSON payload on stdin, or {} — never blocks for long, never raises.

    A daemon thread does the read so a stdin that never closes cannot hold up session
    start (select() does not work on Windows pipes)."""
    stream = stream if stream is not None else sys.stdin
    try:
        if stream is None or stream.isatty():
            return {}
    except Exception:  # noqa: BLE001
        return {}
    box: list = []

    def _read():
        try:
            # One bounded line: the payload is a single JSON line, and waiting for EOF
            # would cost the whole deadline when the writer keeps stdin open.
            box.append(stream.readline(_PAYLOAD_MAX_BYTES))
        except Exception:  # noqa: BLE001
            pass

    t = threading.Thread(target=_read, daemon=True)
    t.start()
    t.join(timeout)
    try:
        data = json.loads(box[0]) if box and box[0].strip() else {}
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _usage_lines(payload: dict | None) -> list[str]:
    """The usage segment (reads summary.json only). Any failure adds nothing."""
    try:
        import usage_report
        summary = usage_report.default_state_dir(CLAUDE) / "summary.json"
        # #DW-6: a real SessionStart payload (Claude Code 2.1.340, 2026-12-08) had NO `model`
        # field, so this is usually None -> the conditional rule. Used only when present.
        return usage_report.session_segment(summary, (payload or {}).get("model"))
    except Exception:  # noqa: BLE001 — never break session start
        return []


def build_digest(cwd: Path | None = None, payload: dict | None = None) -> str:
    cwd = cwd or Path.cwd()
    g_mem = _count_memories(CLAUDE / "memory")
    prefs = _pref_domains(CLAUDE / "memory" / "preferences")
    slug = _project_slug(cwd)
    proj_dir = CLAUDE / "projects" / slug / "memory"
    in_project = proj_dir.is_dir()
    p_mem = _count_memories(proj_dir) if in_project else 0

    if in_project:
        mem_line = f"Memory: global ({g_mem}) + project ({p_mem}) loaded"
    else:
        mem_line = f"Memory: global ({g_mem}) loaded (outside a tracked project)"
    if prefs:
        mem_line += f" · Preferences: {', '.join(prefs)}"

    c = _counts()
    cap_line = f"Environment: {c['skills']} skills · {c['agents']} agents · {c['gates']} gates"
    try:
        pref_lines = _pref_lines(CLAUDE / "memory" / "preferences")
    except Exception:  # noqa: BLE001 — never break session start
        pref_lines = []
    lines = [f"🧠 {mem_line}", f"🛠  {cap_line}"] + pref_lines + _usage_lines(payload)
    return "\n".join(lines)


def main(argv=None) -> int:
    # --hook (SessionStart) and bare invocation behave the same: print the digest.
    try:
        payload = _read_hook_payload() if "--hook" in (argv if argv is not None else sys.argv[1:]) else {}
        print(build_digest(payload=payload))
    except Exception as e:  # noqa: BLE001 — never break session start
        print(f"🧠 memory primer unavailable ({type(e).__name__})", file=sys.stderr)
    return 0


if __name__ == "__main__":
    # #251: this hook prints emoji, and on a cp1252 Windows console that raised
    # UnicodeEncodeError — so the digest EXITED 0 WITH NO OUTPUT and looked exactly
    # like a session with nothing to report. Its own error handler printed an emoji
    # too, so even the failure message failed.
    from portable_cli import run_cli
    raise SystemExit(run_cli(main))
