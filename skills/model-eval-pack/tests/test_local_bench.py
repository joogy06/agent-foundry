"""local_bench: every task's reference passes its own tests, a wrong answer fails, code extraction."""
import os, sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import bench_tasks  # noqa: E402
import local_bench  # noqa: E402


def test_every_reference_passes_its_tests():
    for t in bench_tasks.TASKS:
        assert local_bench.grade(t["reference"], t["tests"])[:2] == (len(t["tests"]),) * 2, t["id"]


def test_longctx_reference_passes_and_retired_rule_fails():
    ref = bench_tasks.LONGCTX_REFERENCE
    n = len(bench_tasks.LONGCTX_TESTS)
    assert local_bench.grade(ref, bench_tasks.LONGCTX_TESTS, bench_tasks.LONGCTX_SUPPORT)[:2] == (n, n)
    retired = ref.replace("prior_orders >= 5", "prior_orders >= 3").replace("* 7 / 100", "* 5 / 100")
    assert local_bench.grade(retired, bench_tasks.LONGCTX_TESTS, bench_tasks.LONGCTX_SUPPORT)[0] < n


def test_longctx_prompt_holds_every_fact():
    p = bench_tasks.build_longctx(50000)
    for path, _ in bench_tasks.LONGCTX_FACTS:
        assert f"=== FILE: {path} ===" in p
    assert len(p) > 50000


def test_extract_code_and_empty_answer():
    text = "<think>```python\ndef wrap(): pass\n```</think>\n```python\ndef other(): pass\n```\n```python\ndef wrap(t, w):\n    return []\n```"
    assert "return []" in local_bench.extract_code(text, "wrap")
    assert local_bench.grade("", ["assert True"]) == (0, 1, "no code block")


def test_grade_survives_crashing_and_looping_code():
    assert local_bench.grade("raise SystemExit(3)", ["assert True"])[0] == 0
    assert local_bench.grade("while True: pass", ["assert True"], timeout=5)[2] == "grader timeout"


# ---- LiveCodeBench suite (synthetic rows; no network) ----
import base64, json, pickle, zlib  # noqa: E402
import lcb_suite  # noqa: E402


def _packed(cases):
    return base64.b64encode(zlib.compress(pickle.dumps(json.dumps(cases)))).decode()


def _row(qid, starter="", func="", cases=(), diff="easy", date="2025-02-01T00:00:00"):
    return {"question_id": qid, "question_title": qid, "question_content": "Add the numbers.",
            "platform": "leetcode" if starter else "atcoder", "contest_date": date, "difficulty": diff,
            "starter_code": starter, "metadata": json.dumps({"func_name": func} if func else {}),
            "public_test_cases": "[]", "private_test_cases": _packed(list(cases))}


def test_lcb_stdin_and_functional_grading():
    stdin = _row("s1", cases=[{"input": "1 2\n", "output": "3\n", "testtype": "stdin"},
                              {"input": "0.5 0.25\n", "output": "0.75", "testtype": "stdin"}])
    good = "a, b = map(float, input().split())\nr = a + b\nprint(int(r) if r == int(r) else r)\n"
    assert lcb_suite.grade(stdin, good)[:2] == (2, 2)
    assert lcb_suite.grade(stdin, "print(0)")[0] == 0
    fn = _row("f1", starter="class Solution:\n    def add(self, a: int, b: List[int]) -> List[int]:\n", func="add",
              cases=[{"input": "1\n[2, 3]", "output": "[3, 4]", "testtype": "functional"}])
    ok = "class Solution:\n    def add(self, a, b):\n        return tuple(a + x for x in b)\n"
    assert lcb_suite.grade(fn, ok)[:2] == (1, 1)
    assert lcb_suite.grade(fn, ok.replace("a + x", "x"))[0] == 0
    assert "starter code" in lcb_suite.prompt(fn) and "stdin" in lcb_suite.prompt(stdin)


def test_lcb_prelude_keeps_builtin_three_argument_pow():
    # the prelude's `from math import *` used to shadow pow with math.pow, crashing correct modular code
    row = _row("p1", cases=[{"input": "3 200\n", "output": "%d\n" % pow(3, 200, 998244353), "testtype": "stdin"}])
    code = "a, b = map(int, input().split())\nprint(pow(a, b, 998244353))\n"
    assert lcb_suite.grade(row, code)[:2] == (1, 1)


def test_lcb_refuses_pickled_objects():
    evil = base64.b64encode(zlib.compress(pickle.dumps(print))).decode()
    try:
        lcb_suite.decode_tests(evil)
        raise AssertionError("pickled global was loaded")
    except pickle.UnpicklingError:
        pass


def test_lcb_selection_is_stable_and_date_filtered():
    rows = {f"q{i}": _row(f"q{i}", diff=("easy", "medium", "hard")[i % 3],
                          date="2024-12-01T00:00:00" if i < 3 else "2025-02-01T00:00:00") for i in range(30)}
    a = lcb_suite.select(rows, "2025-01-01", 4, "seed")
    assert a == lcb_suite.select(rows, "2025-01-01", 4, "seed") and len(a) == 12
    assert not {"q0", "q1", "q2"} & set(a)
    assert a != lcb_suite.select(rows, "2025-01-01", 4, "other-seed")


def test_lcb_windows_path_matches_linux_grades(monkeypatch):
    # PORTABLE is the Windows path (watchdog-thread timeout, no rlimits, no preexec_fn); forced on here
    fn = _row("w1", starter="class Solution:\n    def f(self, a: int) -> int:\n", func="f",
              cases=[{"input": "1", "output": "2", "testtype": "functional"},
                     {"input": "5", "output": "6", "testtype": "functional"}])
    ok = "class Solution:\n    def f(self, a):\n        return a + 1\n"
    hang = "class Solution:\n    def f(self, a):\n        while a == 5:\n            pass\n        return a + 1\n"
    stdin = _row("w2", cases=[{"input": "2\n", "output": "4\n", "testtype": "stdin"}])
    linux = [lcb_suite.grade(fn, ok), lcb_suite.grade(fn, hang, per_case=1.0), lcb_suite.grade(stdin, "print(int(input())*2)")]
    monkeypatch.setattr(lcb_suite, "PORTABLE", True)
    windows = [lcb_suite.grade(fn, ok), lcb_suite.grade(fn, hang, per_case=1.0), lcb_suite.grade(stdin, "print(int(input())*2)")]
    assert windows == linux
    assert linux[1] == (1, 2, "case 2: TimeoutError('case timeout')")


def test_lcb_grades_non_ascii_output():
    row = _row("u1", cases=[{"input": "x\n", "output": "éè✓\n", "testtype": "stdin"}])
    assert lcb_suite.grade(row, "input()\nprint('\\u00e9\\u00e8\\u2713')\n")[:2] == (1, 1)


def test_meminfo_reports_total_and_available():
    m = local_bench.meminfo_kib()
    assert m["MemTotal"] > 0 and 0 < m["MemAvailable"] <= m["MemTotal"]


def test_sampling_override_and_lcb_subset_flags():
    import argparse
    a = argparse.Namespace(presence_penalty=None, lcb_ids=[], notes="n")
    assert local_bench.request_extra(a) == {}            # nothing sent: the server's defaults apply
    assert local_bench.run_notes(a) == "n"
    a = argparse.Namespace(presence_penalty=1.5, lcb_ids=["abc1", "abc2"], notes="")
    assert local_bench.request_extra(a) == {"presence_penalty": 1.5}
    assert local_bench.run_notes(a) == "LCB subset of 2; presence_penalty 1.5"
    a = argparse.Namespace(presence_penalty=None, reasoning_effort="xhigh", lcb_ids=[], notes="n")
    assert local_bench.request_extra(a) == {"reasoning_effort": "xhigh"}
    assert local_bench.run_notes(a) == "n; reasoning_effort xhigh"


def test_system_request_json_and_recheck_flags(tmp_path):
    f = tmp_path / "sys.txt"
    f.write_text("Think hard.", encoding="utf-8")
    import argparse
    a = argparse.Namespace(
        notes="", lcb_ids=[], presence_penalty=None, reasoning_effort="high",
        system=local_bench.text_arg("@" + str(f)),
        request_json=local_bench.json_object('{"logit_bias": {"248069": -100}, "reasoning_effort": "xhigh"}'),
        recheck_below=2000)
    # --request-json goes last and wins over --reasoning-effort
    assert local_bench.request_extra(a) == {"reasoning_effort": "xhigh", "logit_bias": {"248069": -100}}
    assert local_bench.start_messages(a, "task") == [{"role": "system", "content": "Think hard."},
                                                      {"role": "user", "content": "task"}]
    notes = local_bench.run_notes(a)
    assert "system prompt" in notes and "recheck below 2000 chars" in notes and "logit_bias" in notes
    short = {"reasoning": "x" * 10, "content": "a", "completion_tokens": 5, "wall_s": 1.0, "ttft_s": 0.2}
    long_ = {"reasoning": "y" * 5000, "content": "b", "completion_tokens": 900, "wall_s": 9.0, "ttft_s": 0.3}
    assert local_bench.needs_recheck(a, short) and not local_bench.needs_recheck(a, long_)
    m = local_bench.merge_recheck(short, long_)
    assert (m["content"], m["completion_tokens"], m["wall_s"], m["ttft_s"]) == ("b", 905, 10.0, 0.2)
    assert len(m["reasoning"]) == 5010


def test_flags_default_to_a_plain_request():
    import argparse
    a = argparse.Namespace(presence_penalty=None, reasoning_effort=None, system=None, request_json=None, recheck_below=0)
    assert local_bench.request_extra(a) == {}
    assert local_bench.start_messages(a, "t") == [{"role": "user", "content": "t"}]
    assert not local_bench.needs_recheck(a, {"reasoning": ""})


def test_request_json_rejects_non_objects():
    import argparse, pytest
    with pytest.raises(argparse.ArgumentTypeError):
        local_bench.json_object("[1, 2]")


def test_host_specs_engine_version_has_no_leading_separator(monkeypatch):
    """A per-model engine found with no `strata --version`: the version is not '; ...'."""
    engine = "/opt/strata/components/shapes/qwen4/engine/0.3.1-abc/strata-q4-lite"

    def fake_sh(cmd):
        return f"{engine} --serve --model /m/q4.gguf --kv q8" if cmd.startswith("ps ") else ""

    def no_health(url, timeout=10):
        raise OSError("down")

    monkeypatch.setattr(local_bench, "sh", fake_sh)
    monkeypatch.setattr(local_bench, "get_json", no_health)
    spec = local_bench.host_specs("http://127.0.0.1:1/v1")
    assert spec["engine_version"] == "qwen4 engine 0.3.1"
