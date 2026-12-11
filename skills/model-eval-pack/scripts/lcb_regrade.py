#!/usr/bin/env python3
"""Re-grade saved LiveCodeBench answers with the current grader, without asking the model again.

Reads each run's raw answers (results/raw/<run_id>/lcb.<id>.c1.r<rep>.md, written by local_bench.py) and
grades the extracted code against the same manifest. Prints old and new pass per problem that changed and
a per-run total. Read-only: bench_runs.csv is not rewritten.

    python3 lcb_regrade.py --out results [--only-failed] RUN_ID [RUN_ID ...]
"""
import argparse, csv, os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lcb_suite  # noqa: E402
from local_bench import extract_code  # noqa: E402

ANSWER = "\n\n----- ANSWER -----\n\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--cache", default="~/.cache/local-bench/lcb")
    ap.add_argument("--only-failed", action="store_true", help="re-grade only answers that failed before")
    ap.add_argument("runs", nargs="+")
    a = ap.parse_args()
    man, rows = lcb_suite.manifest(a.out, "v6", os.path.expanduser(a.cache), None, None, None)
    old = {}
    for r in csv.DictReader(open(os.path.join(a.out, "bench_runs.csv"), encoding="utf-8")):
        if r["suite"] == "lcb":
            old[(r["run_id"], r["task"], r.get("repeat") or "1")] = r
    for run in a.runs:
        rid = next((k[0] for k in old if k[0].startswith(run)), None)
        if not rid:
            print(run, "no LCB rows"); continue
        before = after = n = 0
        for (r_id, task, rep), r in sorted(old.items()):
            if r_id != rid:
                continue
            n += 1; was = r["pass"] == "True"; before += was
            if a.only_failed and was:
                after += 1; continue
            path = os.path.join(a.out, "raw", rid, f"lcb.{task}.c1.r{rep}.md")
            if not os.path.exists(path):
                after += was; print(rid[:15], task, "no raw answer, kept", was); continue
            text = open(path, encoding="utf-8").read()
            content = text.split(ANSWER, 1)[1] if ANSWER in text else text
            row = rows[task]
            passed, total, err = lcb_suite.grade(row, extract_code(content, "Solution" if row["starter_code"].strip() else ""))
            now = total > 0 and passed == total
            after += now
            if now != was:
                print(rid[:15], task, r["difficulty"], "was", "P" if was else "-", "now", "P" if now else "-",
                      f"{passed}/{total}", (err or "")[:80].replace("\n", " "))
        print(f"{rid}: {before}/{n} -> {after}/{n}")


if __name__ == "__main__":
    main()
