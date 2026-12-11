#!/usr/bin/env python3
"""test_studio_incumbent.py -- keep current as a valid outcome (the incumbent variant).

Design docs/plans/2026-12-02-evidence-grade-and-keep-current-design.md, section 2c (DW-5):
  - `plan` with and without `--incumbent`; a file or a directory; refusals leave nothing behind;
    every shipped profile takes it
  - the incumbent is one more unlabelled variant under the reserved seat `incumbent`: no maker is
    spawned for it, it is copied into its variant directory, `distance` skips it
  - no critic brief names it, and its missing direction contract does not make it stand out
  - incumbent wins -> `keep_current: true`, borrow cards are suggestions, no winner re-make, the
    hand-over says keep the current version
  - incumbent loses -> the normal flow, `keep_current: false`
  - `keep_current` is the runner's word: a critic's value is overruled
  - a re-make round keeps the incumbent as it was
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_studio_runner as base  # noqa: E402
from test_studio_runner import PAGE, SECTION, SKILLS, Studio, cli, small_profile, stand_in_capture  # noqa: E402

studio = base.studio

CURRENT_PAGE = PAGE.replace("<h2>First section</h2>", "<h2>First section of the live page</h2>")


def no_baseline(**changes) -> dict:
    profile = small_profile(**changes)
    del profile["baseline"]
    return profile


def failed_capture(only: str):
    """A capture that does not run for the variant named `only`, and runs clean for every other."""
    clean = stand_in_capture()

    def capture(variant: Path, run_dir: Path, out: Path, *, timeout_s: float = 180.0):
        if variant.name != only:
            return clean(variant, run_dir, out, timeout_s=timeout_s)
        evidence = json.loads(json.dumps(base.EVIDENCE))
        evidence["capture"] = {"status": "failed", "gap": None, "detail": "the page loads from the network"}
        for row in evidence["floor_rows"]:
            row["result"] = "not_run"
        evidence["tiles"], evidence["motion_frames"], evidence["tile_index"] = [], [], []
        out.mkdir(parents=True, exist_ok=True)
        (out / "evidence.json").write_text(json.dumps(evidence), encoding="utf-8")
        return 1, evidence

    return capture


class Incumbent(Studio):

    def current_file(self) -> Path:
        path = self.tmp / "current" / "live.html"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(CURRENT_PAGE, encoding="utf-8")
        return path

    def profile_path(self, profile: dict) -> Path:
        path = self.tmp / f"profile-{len(list(self.tmp.glob('profile-*')))}.json"
        path.write_text(json.dumps(profile), encoding="utf-8")
        return path

    def planned(self, *more: str, profile: dict = None, mode: str = "full") -> tuple:
        code, out = self.plan(*more, profile=self.profile_path(profile or no_baseline()), mode=mode)
        return code, out

    def incumbent_run(self, incumbent: Path = None, profile: dict = None, mode: str = "full") -> studio.Run:
        code, out = self.planned("--incumbent", str(incumbent or self.current_file()), profile=profile, mode=mode)
        self.assertEqual(code, 0, out)
        run = studio.Run(Path(re.search(r"^directory: (.+)$", out, re.M).group(1)))
        studio.write_briefs(run)
        return studio.Run(run.dir)

    def make_rivals(self, run: studio.Run) -> None:
        """Stand-in pieces for the made variants only: the incumbent is the runner's copy."""
        for variant in run.variants:
            seat = run.seat_of(variant)
            if seat == studio.INCUMBENT:
                continue
            target = run.dir / "variants" / variant
            target.mkdir(parents=True, exist_ok=True)
            (target / "index.html").write_text(PAGE, encoding="utf-8")
            values = {"seat-a": base.QUIET, "seat-b": base.LOUD}.get(seat, base.MIDDLE)
            (target / "direction-contract.md").write_text(base.contract(values), encoding="utf-8")

    def opened(self, run: studio.Run) -> studio.Run:
        self.make_rivals(run)
        studio.check_distance(run)
        studio.capture_variants(run, capture_fn=stand_in_capture())
        studio.open_verdict(run)
        return studio.Run(run.dir)

    def judge(self, run: studio.Run, winner: str, borrowed: list = None, **more) -> None:
        self.fill_all(run, winner, borrowed=borrowed, **more)
        for read in range(1, run.plan["reads"] + 1):           # the incumbent has no contract, so no tells
            path = run.dir / "verdicts" / f"read-{read}.json"
            record = json.loads(path.read_text(encoding="utf-8"))
            for entry in record["critic"]["tells"]:
                if entry["variant"] == run.incumbent:
                    entry["tells"] = []
            path.write_text(json.dumps(record), encoding="utf-8")

    # -- plan ----------------------------------------------------------------------------------

    def test_a_plan_without_an_incumbent_has_none(self) -> None:
        code, out = self.planned()
        self.assertEqual(code, 0, out)
        self.assertNotIn("incumbent:", out)
        run = studio.Run(Path(re.search(r"^directory: (.+)$", out, re.M).group(1)))
        self.assertIsNone(run.incumbent)
        self.assertFalse(run.plan["incumbent"])
        self.assertEqual(run.record["incumbent"], {"present": False})
        self.assertNotIn(studio.INCUMBENT, run.record["variant_map"].values())
        remake = next(s for s in run.plan["steps"] if s["id"] == "winner-remake")
        self.assertEqual(remake["when"], "always")

    def test_a_plan_with_an_incumbent_file_adds_one_variant_and_no_spawn(self) -> None:
        code, without = self.planned()
        self.assertEqual(code, 0, without)
        run = self.incumbent_run()
        self.assertEqual(len(run.variants), 3)
        self.assertEqual(sorted(run.record["variant_map"].values()), ["incumbent", "seat-a", "seat-b"])
        self.assertEqual(run.record["incumbent"]["variant"], run.incumbent)
        self.assertEqual(run.seat_of(run.incumbent), studio.INCUMBENT)
        copied = run.dir / "variants" / run.incumbent / "index.html"
        self.assertEqual(copied.read_text(encoding="utf-8"), CURRENT_PAGE)
        self.assertTrue(run.plan["incumbent"])
        self.assertFalse([s for s in run.plan["steps"] if s["kind"] == "spawn" and s.get("seat") == "incumbent"])
        first = re.search(r"^agents: .*$", without, re.M).group(0)
        code, out = cli("plan", "--profile", str(self.profile_path(no_baseline())), "--brief", str(self.brief_path),
                        "--mode", "full", "--run-root", str(self.runs), "--skills-root", str(self.tree),
                        "--incumbent", str(self.current_file()))
        self.assertEqual(code, 0, out)
        self.assertEqual(re.search(r"^agents: .*$", out, re.M).group(0), first)   # the count does not change
        self.assertIn("incumbent: the current version is one more unlabelled variant", out)
        remake = next(s for s in run.plan["steps"] if s["id"] == "winner-remake")
        self.assertEqual(remake["when"], studio.NOT_KEEP_CURRENT)
        self.assertNotIn("briefs/incumbent.md", [str(p.relative_to(run.dir)) for p in (run.dir / "briefs").iterdir()])

    def test_a_directory_is_copied_whole_and_must_hold_the_output(self) -> None:
        folder = self.tmp / "site"
        (folder / "assets").mkdir(parents=True)
        (folder / "index.html").write_text(CURRENT_PAGE, encoding="utf-8")
        (folder / "assets" / "site.css").write_text("body { margin: 0; }\n", encoding="utf-8")
        run = self.incumbent_run(folder)
        target = run.dir / "variants" / run.incumbent
        self.assertEqual((target / "assets" / "site.css").read_text(encoding="utf-8"), "body { margin: 0; }\n")
        self.assertEqual(run.record["incumbent"]["files"], 2)

        (folder / "index.html").rename(folder / "home.html")
        runs_before = sorted(p.name for p in self.runs.iterdir())
        code, out = self.planned("--incumbent", str(folder))
        self.assertEqual(code, 2)
        self.assertIn("incumbent_without_output", out)
        self.assertEqual(sorted(p.name for p in self.runs.iterdir()), runs_before)

    def test_a_missing_incumbent_or_one_with_a_link_is_refused_before_anything_is_written(self) -> None:
        code, out = self.planned("--incumbent", str(self.tmp / "nowhere"))
        self.assertEqual(code, 2)
        self.assertIn("incumbent_missing", out)
        self.assertFalse(self.runs.exists())
        if not hasattr(os, "symlink"):
            return
        folder = self.tmp / "linked"
        folder.mkdir()
        (folder / "index.html").write_text(CURRENT_PAGE, encoding="utf-8")
        try:
            os.symlink(str(self.tmp / "brief.json"), str(folder / "data.json"))
        except OSError:
            self.skipTest("symbolic links are not available here")
        code, out = self.planned("--incumbent", str(folder))
        self.assertEqual(code, 2)
        self.assertIn("incumbent_holds_a_link", out)
        self.assertFalse(self.runs.exists())

    def test_incumbent_is_a_reserved_seat(self) -> None:
        self.assertIn("incumbent", studio.RESERVED_SEATS)
        taken = small_profile()
        taken["functions"][0]["seats"][0]["id"] = "incumbent"
        self.assertIn("seat_id_taken", [code for code, _ in studio.profile_problems(taken)])

    def test_every_shipped_profile_takes_an_incumbent(self) -> None:
        briefs = {"website-page": base.BRIEF, "article": base.ARTICLE_BRIEF,
                  "social-post": {"platform": "LinkedIn", "reader": "A builder.", "action": "Read the guide.",
                                  "proof": "Two cards measured."},
                  "cv": {"role": "Engineer", "achievements": "Shipped a runner.", "voice": "plain"}}
        for name, brief in briefs.items():
            with self.subTest(profile=name):
                profile = json.loads((studio.PROFILES_DIR / f"{name}.json").read_text(encoding="utf-8"))
                current = self.tmp / f"current-{name}" / "piece"
                current.parent.mkdir(parents=True, exist_ok=True)
                current.write_text("# The current piece\n", encoding="utf-8")
                self.brief_path.write_text(json.dumps(brief), encoding="utf-8")
                code, out = cli("plan", "--profile", name, "--brief", str(self.brief_path), "--mode", "light",
                                "--run-root", str(self.runs / name), "--skills-root", str(SKILLS),
                                "--incumbent", str(current))
                self.assertEqual(code, 0, out)
                run = studio.Run(Path(re.search(r"^directory: (.+)$", out, re.M).group(1)))
                output = profile["functions"][0]["output"]
                self.assertTrue((run.dir / "variants" / run.incumbent / output).is_file())

    # -- distance and blinding -----------------------------------------------------------------

    def test_distance_skips_the_incumbent_which_has_no_contract(self) -> None:
        run = self.incumbent_run()
        self.make_rivals(run)
        self.assertFalse((run.dir / "variants" / run.incumbent / "direction-contract.md").exists())
        self.assertEqual(studio.check_distance(run), {"visual": "distinct"})

    def test_no_critic_brief_names_the_incumbent_and_it_does_not_stand_out(self) -> None:
        run = self.opened(self.incumbent_run())
        for read in (1, 2):
            text = (run.dir / "briefs" / f"critic-read-{read}.md").read_text(encoding="utf-8")
            outside = text.replace(str(run.dir), "").lower()
            self.assertNotIn("incumbent", outside)
            self.assertNotIn("current version", outside)
            self.assertNotIn(str(self.tmp / "current"), text)
            self.assertIn(studio.NO_CONTRACT_RULE, text)
            lines = re.findall(r"^- Direction contract.*$", text, re.M)
            self.assertEqual(len(lines), len(run.variants))
            self.assertEqual({re.sub(r"variant-\d+", "variant-N", line) for line in lines},
                             {"- Direction contract, where the variant has one: "
                              "`variants/variant-N/direction-contract.md`"})
        skeleton = json.loads((run.dir / "verdicts" / "skeleton.json").read_text(encoding="utf-8"))
        self.assertNotIn("incumbent", json.dumps(skeleton).lower())

    def test_the_users_own_brief_may_say_incumbent(self) -> None:
        """E: the guard reads what the runner wrote, not the user's words; blinding is unchanged."""
        self.brief_path.write_text(json.dumps(dict(base.BRIEF, subject="Beat the incumbent page.")), encoding="utf-8")
        run = self.opened(self.incumbent_run())
        text = (run.dir / "briefs" / "critic-read-1.md").read_text(encoding="utf-8")
        self.assertIn("Beat the incumbent page.", text)

    def test_a_critic_brief_whose_runner_lines_would_name_the_incumbent_is_refused(self) -> None:
        run = self.incumbent_run()
        self.make_rivals(run)
        studio.check_distance(run)
        studio.capture_variants(run, capture_fn=stand_in_capture())
        leaky = studio._contract_line
        incumbent = run.incumbent
        studio._contract_line = lambda r, v: leaky(r, v) + (" (the incumbent)" if v == incumbent else "")
        self.addCleanup(setattr, studio, "_contract_line", leaky)
        with self.assertRaises(studio.Refused) as caught:
            studio.open_verdict(studio.Run(run.dir))
        self.assertEqual(caught.exception.problems, [("critic_brief_would_name_the_incumbent", "")])

    # -- the verdict -----------------------------------------------------------------------------

    def test_the_incumbent_wins_keep_current_and_no_remake(self) -> None:
        run = self.opened(self.incumbent_run())
        loser = next(v for v in run.variants if v != run.incumbent)
        self.judge(run, run.incumbent, borrowed=[
            {"from": loser, "kind": "fragment", "what": "the first section", "why": "It carries the proof.",
             "locator": {"markup": SECTION}}])
        code, out = cli("verdict", "check", "--run", str(run.dir))
        self.assertEqual(code, 0, out)
        run = studio.Run(run.dir)
        record = json.loads((run.dir / "verdicts" / "record.json").read_text(encoding="utf-8"))
        self.assertIs(record["keep_current"], True)
        self.assertEqual(studio.studio_verdict.shape_problems(record, studio.studio_verdict.load_schema(),
                                                              studio.studio_verdict.load_schema()), [])
        verdict = run.record["verdict"]
        self.assertIs(verdict["keep_current"], True)
        self.assertEqual(verdict["winner_seat"], "incumbent")
        self.assertEqual(verdict["suggestions"], ["borrow-cards/card-1"])
        self.assertFalse((run.dir / "briefs" / "winner-remake.md").exists())
        self.assertEqual((run.dir / "final" / "index.html").read_text(encoding="utf-8"), CURRENT_PAGE)

        code, out = cli("handover", "--run", str(run.dir))
        self.assertEqual(code, 0, out)
        handover = (run.dir / "handover.md").read_text(encoding="utf-8")
        self.assertIn("**Keep the current version.**", handover)
        self.assertIn("## Suggestions", handover)
        self.assertIn("not a brief to re-make anything", handover)
        self.assertIn("`borrow-cards/card-1/`", handover)
        self.assertNotIn("## Borrowed parts", handover)
        self.assertEqual((run.dir / "final" / "index.html").read_text(encoding="utf-8"), CURRENT_PAGE)
        ledger = [json.loads(line) for line in (self.runs / "win-ledger.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertIs(ledger[-1]["keep_current"], True)

    def test_the_incumbent_loses_and_the_run_goes_on_as_usual(self) -> None:
        run = self.opened(self.incumbent_run())
        winner = next(v for v in run.variants if v != run.incumbent)
        self.judge(run, winner)
        code, out = cli("verdict", "check", "--run", str(run.dir))
        self.assertEqual(code, 0, out)
        run = studio.Run(run.dir)
        record = json.loads((run.dir / "verdicts" / "record.json").read_text(encoding="utf-8"))
        self.assertIs(record["keep_current"], False)
        self.assertIs(run.record["verdict"]["keep_current"], False)
        self.assertNotIn("suggestions", run.record["verdict"])
        brief = (run.dir / "briefs" / "winner-remake.md").read_text(encoding="utf-8")
        self.assertNotIn("incumbent", brief.replace(str(run.dir), "").lower())
        self.assertFalse((run.dir / "final").exists())
        code, out = cli("handover", "--run", str(run.dir))
        self.assertEqual(code, 0, out)
        handover = (run.dir / "handover.md").read_text(encoding="utf-8")
        self.assertNotIn("Keep the current version", handover)
        self.assertIn("## Borrowed parts", handover)

    def test_keep_current_is_the_runners_word_not_the_critics(self) -> None:
        code, out = self.planned()
        self.assertEqual(code, 0, out)
        run = studio.Run(Path(re.search(r"^directory: (.+)$", out, re.M).group(1)))
        studio.write_briefs(run)
        run = self.judged(studio.Run(run.dir))
        winner = run.variants[0]
        self.fill_all(run, winner)
        for read in range(1, run.plan["reads"] + 1):
            path = run.dir / "verdicts" / f"read-{read}.json"
            record = json.loads(path.read_text(encoding="utf-8"))
            record["keep_current"] = True
            path.write_text(json.dumps(record), encoding="utf-8")
        code, out = cli("verdict", "check", "--run", str(run.dir))
        self.assertEqual(code, 0, out)
        record = json.loads((run.dir / "verdicts" / "record.json").read_text(encoding="utf-8"))
        self.assertNotIn("keep_current", record)
        self.assertNotIn("keep_current", studio.Run(run.dir).record["verdict"])

    def test_no_award_rules_are_unchanged_and_a_remake_round_keeps_the_incumbent(self) -> None:
        run = self.incumbent_run()
        self.make_rivals(run)
        studio.check_distance(run)
        studio.capture_variants(run, capture_fn=stand_in_capture({v: "contrast-text" for v in run.variants}))
        studio.open_verdict(run)
        run = studio.Run(run.dir)
        # every variant fails a blocking row, the incumbent too: naming it the winner is refused
        self.judge(run, run.incumbent)
        code, out = cli("verdict", "check", "--run", str(run.dir))
        self.assertEqual(code, 2, out)
        self.assertIn("no_award_required", out)
        run = studio.Run(run.dir)
        self.judge(run, run.variants[0])
        for read in range(1, run.plan["reads"] + 1):
            path = run.dir / "verdicts" / f"read-{read}.json"
            record = json.loads(path.read_text(encoding="utf-8"))
            record["critic"].update(
                reads=[{"read": read, "pick": None}], outcome="no_award", winner=None,
                no_award={"reason": "all_fail_blocking"}, borrowed=[],
                rubric=[{"criterion": "The one action is reachable", "visitor_mode": "persuade",
                         "favours": "none", "reason": "Every variant fails a blocking row."}],
                rejected=[{"variant": v, "reason": "Fails contrast-text."} for v in run.variants])
            path.write_text(json.dumps(record), encoding="utf-8")
        code, out = cli("verdict", "check", "--run", str(run.dir))
        self.assertEqual(code, 3, out)
        run = studio.Run(run.dir)
        self.assertNotIn("keep_current", json.dumps(run.record["verdict"]).replace('"keep_current": false', ""))
        studio.remake_round(run)
        run = studio.Run(run.dir)
        self.assertEqual((run.dir / "variants" / run.incumbent / "index.html").read_text(encoding="utf-8"),
                         CURRENT_PAGE)
        self.assertFalse(any((run.dir / "variants" / run.incumbent).glob("direction-contract.md")))

    # -- finish passes and final/ (A, B) ------------------------------------------------------------

    def kept_current(self) -> studio.Run:
        run = self.opened(self.incumbent_run())
        self.judge(run, run.incumbent)
        code, out = cli("verdict", "check", "--run", str(run.dir))
        self.assertEqual(code, 0, out)
        return studio.Run(run.dir)

    def test_after_keep_current_the_finish_briefs_are_read_only(self) -> None:
        run = self.kept_current()
        brief = (run.dir / "briefs" / "last-pass.md").read_text(encoding="utf-8")
        self.assertIn("Read-only", brief)
        self.assertIn("do not edit any file in `final/`", brief)
        self.assertNotIn("fixes you made in `final/`", brief)
        self.assertNotIn("editing files outside `final/` and `finish/`", brief)

    def test_handover_refuses_a_final_that_is_no_longer_the_judged_current_version(self) -> None:
        run = self.kept_current()
        (run.dir / "final" / "index.html").write_text(CURRENT_PAGE + "<!-- a finish pass edit -->", encoding="utf-8")
        code, out = cli("handover", "--run", str(run.dir))
        self.assertEqual(code, 3, out)
        self.assertIn("stopped: final_not_the_current_version", out)
        self.assertFalse(studio.Run(run.dir).closed())
        shutil.rmtree(run.dir / "final")                      # the runner copies the judged version back
        code, out = cli("handover", "--run", str(run.dir))
        self.assertEqual(code, 0, out)
        self.assertEqual((run.dir / "final" / "index.html").read_text(encoding="utf-8"), CURRENT_PAGE)

    def test_a_reopened_verdict_with_a_made_winner_sets_the_current_final_aside(self) -> None:
        run = self.kept_current()
        made = [v for v in run.variants if v != run.incumbent]
        studio.capture_variants(run, only=made[0], capture_fn=stand_in_capture())   # the verdict is open again
        run = studio.Run(run.dir)
        self.judge(run, made[1])
        code, out = cli("verdict", "check", "--run", str(run.dir))
        self.assertEqual(code, 0, out)
        run = studio.Run(run.dir)
        self.assertIs(run.record["verdict"]["keep_current"], False)
        self.assertFalse((run.dir / "final").exists())
        self.assertTrue((run.dir / "briefs" / "winner-remake.md").is_file())
        brief = (run.dir / "briefs" / "last-pass.md").read_text(encoding="utf-8")
        self.assertIn("fixes you made in `final/`", brief)       # the finish briefs are the usual ones again
        code, out = cli("handover", "--run", str(run.dir))
        self.assertEqual(code, 0, out)
        self.assertEqual((run.dir / "final" / "index.html").read_text(encoding="utf-8"), PAGE)

    def test_a_reopened_verdict_won_by_the_current_version_replaces_a_remade_final(self) -> None:
        run = self.opened(self.incumbent_run())
        made = [v for v in run.variants if v != run.incumbent]
        self.judge(run, made[1])
        self.assertEqual(cli("verdict", "check", "--run", str(run.dir))[0], 0)
        run = studio.Run(run.dir)
        (run.dir / "final").mkdir()                               # the winning maker's re-make
        (run.dir / "final" / "index.html").write_text(PAGE + "<!-- remade -->", encoding="utf-8")
        (run.dir / "final" / "remake-notes.md").write_text("card-1: taken\n", encoding="utf-8")
        studio.capture_variants(run, only=made[0], capture_fn=stand_in_capture())
        run = studio.Run(run.dir)
        self.judge(run, run.incumbent)
        code, out = cli("verdict", "check", "--run", str(run.dir))
        self.assertEqual(code, 0, out)
        run = studio.Run(run.dir)
        self.assertIs(run.record["verdict"]["keep_current"], True)
        self.assertEqual(sorted(p.name for p in (run.dir / "final").iterdir()), ["index.html"])
        self.assertEqual((run.dir / "final" / "index.html").read_text(encoding="utf-8"), CURRENT_PAGE)
        self.assertFalse((run.dir / "briefs" / "winner-remake.md").exists())
        kept = list((run.dir / "archive").glob("final-*/index.html"))
        self.assertEqual([p.read_text(encoding="utf-8") for p in kept], [PAGE + "<!-- remade -->"])
        self.assertEqual(cli("handover", "--run", str(run.dir))[0], 0)

    # -- no maker for the current version (C) --------------------------------------------------------

    def test_a_current_version_that_does_not_capture_stays_in_the_pool_and_uses_no_repair(self) -> None:
        run = self.incumbent_run()
        self.make_rivals(run)
        studio.check_distance(run)
        incumbent = run.incumbent
        done = studio.capture_variants(run, capture_fn=failed_capture(incumbent))
        self.assertEqual(done[incumbent]["status"], "failed")
        run = studio.Run(run.dir)
        self.assertEqual(run.record["repairs"]["used"], 0)
        self.assertIs(run.record["incumbent"]["eligible"], False)
        self.assertIn("cannot win", run.record["incumbent"]["note"])
        studio.open_verdict(run)                                   # it is not refused: the incumbent stays in
        run = studio.Run(run.dir)
        self.assertIn(incumbent, [v["id"] for v in run.record["skeleton"]["runner"]["variants"]])
        self.judge(run, incumbent)
        code, out = cli("verdict", "check", "--run", str(run.dir))
        self.assertEqual(code, 2, out)
        self.assertIn("winner_ineligible", out)
        run = studio.Run(run.dir)
        self.judge(run, next(v for v in run.variants if v != incumbent))
        self.assertEqual(cli("verdict", "check", "--run", str(run.dir))[0], 0)
        code, out = cli("handover", "--run", str(run.dir))
        handover = (run.dir / "handover.md").read_text(encoding="utf-8")
        self.assertIn("did not run clean", handover)

    def test_the_capture_command_says_the_current_version_cannot_win_and_does_not_stop(self) -> None:
        run = self.incumbent_run()
        self.make_rivals(run)
        studio.check_distance(run)
        original = studio._capture_fn
        studio._capture_fn = lambda: failed_capture(run.incumbent)
        self.addCleanup(setattr, studio, "_capture_fn", original)
        code, out = cli("capture", "--run", str(run.dir))
        self.assertEqual(code, 0, out)
        self.assertIn("tell the user", out)

    def test_the_current_version_cannot_be_selected_for_repair(self) -> None:
        run = self.opened(self.incumbent_run())
        self.judge(run, run.incumbent, selected_for_repair=True)
        code, out = cli("verdict", "check", "--run", str(run.dir))
        self.assertEqual(code, 2, out)
        self.assertIn("repair_not_possible", out)

    def test_a_changed_current_version_is_refused_and_an_unchanged_retry_is_not(self) -> None:
        run = self.incumbent_run()
        self.make_rivals(run)
        studio.check_distance(run)
        page = run.dir / "variants" / run.incumbent / "index.html"
        page.write_text(CURRENT_PAGE + "<!-- repaired -->", encoding="utf-8")
        with self.assertRaises(studio.Refused) as caught:
            studio.capture_variants(run, capture_fn=stand_in_capture())
        self.assertEqual(caught.exception.problems, [("incumbent_changed", run.incumbent)])
        page.write_text(CURRENT_PAGE, encoding="utf-8")
        studio.capture_variants(studio.Run(run.dir), capture_fn=failed_capture(run.incumbent))
        studio.capture_variants(studio.Run(run.dir), only=run.incumbent, capture_fn=stand_in_capture())
        run = studio.Run(run.dir)
        self.assertEqual(run.record["repairs"]["used"], 0)           # an unchanged retry is no repair
        self.assertIs(run.record["incumbent"]["eligible"], True)
        studio.open_verdict(run)
        run = studio.Run(run.dir)
        studio.capture_variants(run, only=run.incumbent, capture_fn=stand_in_capture())   # after it opened, too
        self.assertEqual(studio.Run(run.dir).record["repairs"]["used"], 1)

    def test_keep_current_needs_the_content_of_the_original_snapshot(self) -> None:
        run = self.opened(self.incumbent_run())
        page = run.dir / "variants" / run.incumbent / "index.html"
        page.write_text(CURRENT_PAGE + "<!-- repaired -->", encoding="utf-8")
        run.record["captures"][run.incumbent][-1]["source_sha256"] = studio.source_hash(page.parent)
        run.save()                                                # a record made to agree with the edit
        self.judge(run, run.incumbent)
        code, out = cli("verdict", "check", "--run", str(run.dir))
        self.assertEqual(code, 2, out)
        self.assertIn("incumbent_changed", out)
        self.assertNotIn("keep_current", studio.Run(run.dir).record["verdict"])

    # -- a previous studio final/ as the current version (D) -------------------------------------------

    def test_inherited_contract_metadata_is_left_out_of_the_current_version(self) -> None:
        folder = self.tmp / "previous-final"
        (folder / "assets").mkdir(parents=True)
        (folder / "index.html").write_text(CURRENT_PAGE, encoding="utf-8")
        (folder / "assets" / "site.css").write_text("body { margin: 0; }\n", encoding="utf-8")
        (folder / "direction-contract.md").write_text(base.contract(base.QUIET), encoding="utf-8")
        (folder / "remake-notes.md").write_text("card-1: taken\n", encoding="utf-8")
        run = self.incumbent_run(folder)
        target = run.dir / "variants" / run.incumbent
        self.assertEqual(sorted(p.relative_to(target).as_posix() for p in target.rglob("*") if p.is_file()),
                         ["assets/site.css", "index.html"])
        self.assertEqual(run.record["incumbent"]["left_out"], ["direction-contract.md", "remake-notes.md"])
        run = self.opened(run)
        entry = next(v for v in run.record["skeleton"]["runner"]["variants"] if v["id"] == run.incumbent)
        self.assertNotIn("direction_contract", entry)


    def test_a_remake_round_brings_the_incumbent_back_as_it_was(self) -> None:
        run = self.incumbent_run()
        self.make_rivals(run)
        studio.check_distance(run)
        studio._archive(run, "round-1", ("variants",))
        run = studio.Run(run.dir)
        self.assertEqual((run.dir / "variants" / run.incumbent / "index.html").read_text(encoding="utf-8"),
                         CURRENT_PAGE)
        made = [v for v in run.variants if v != run.incumbent]
        self.assertTrue(all(not any((run.dir / "variants" / v).iterdir()) for v in made))


class WrittenIncumbent(base.Written):
    """The incumbent of written work: claim-checked like any draft, never named to the critic."""

    def test_an_article_incumbent_is_claim_checked_and_the_critic_brief_does_not_name_it(self) -> None:
        current = self.tmp / "live-article.md"
        current.write_text(base.CLEAN, encoding="utf-8")
        self.brief_path.write_text(json.dumps(base.ARTICLE_BRIEF), encoding="utf-8")
        code, out = cli("plan", "--profile", "article", "--brief", str(self.brief_path), "--mode", "light",
                        "--run-root", str(self.runs), "--skills-root", str(SKILLS), "--incumbent", str(current))
        self.assertEqual(code, 0, out)
        run = studio.Run(Path(re.search(r"^directory: (.+)$", out, re.M).group(1)))
        studio.write_briefs(run)
        run = studio.Run(run.dir)
        self.drafts(run, {"copy-a": base.GOOD, "copy-b": base.CLEAN})
        self.assertEqual((run.dir / "variants" / run.incumbent / "article.md").read_text(encoding="utf-8"), base.CLEAN)
        studio.check_distance(run)
        cli("claims", "--run", str(run.dir))
        run = studio.Run(run.dir)
        self.assertIn(run.incumbent, run.record["captures"])
        studio.open_verdict(run)
        text = (run.dir / "briefs" / "critic-read-1.md").read_text(encoding="utf-8")
        self.assertNotIn("incumbent", text.replace(str(run.dir), "").lower())
        self.assertIn(studio.NO_CONTRACT_RULE, text)

    def test_an_article_incumbent_that_wins_goes_through_the_hand_over(self) -> None:
        """G: final/ is the current version, and the final text check runs on it before the hand-over."""
        current = self.tmp / "live-article.md"
        current.write_text(base.CLEAN, encoding="utf-8")
        self.brief_path.write_text(json.dumps(base.ARTICLE_BRIEF), encoding="utf-8")
        code, out = cli("plan", "--profile", "article", "--brief", str(self.brief_path), "--mode", "light",
                        "--run-root", str(self.runs), "--skills-root", str(SKILLS), "--incumbent", str(current))
        self.assertEqual(code, 0, out)
        run = studio.Run(Path(re.search(r"^directory: (.+)$", out, re.M).group(1)))
        studio.write_briefs(run)
        run = studio.Run(run.dir)
        self.drafts(run, {"copy-a": base.GOOD, "copy-b": base.GOOD})
        studio.check_distance(run)
        cli("claims", "--run", str(run.dir))
        run = studio.Run(run.dir)
        studio.open_verdict(run)
        run = studio.Run(run.dir)
        self.judge(run, run.incumbent)
        code, out = cli("verdict", "check", "--run", str(run.dir))
        self.assertEqual(code, 0, out)
        run = studio.Run(run.dir)
        self.assertIs(run.record["verdict"]["keep_current"], True)
        self.assertEqual((run.dir / "final" / "article.md").read_text(encoding="utf-8"), base.CLEAN)
        code, out = cli("handover", "--run", str(run.dir))
        self.assertEqual(code, 0, out)
        run = studio.Run(run.dir)
        self.assertTrue(run.closed())
        self.assertEqual(run.record["final_check"]["failed_rows"], [])
        self.assertTrue((run.dir / "final-check" / "claim-list.json").is_file())
        self.assertEqual((run.dir / "final" / "article.md").read_text(encoding="utf-8"), base.CLEAN)
        self.assertIn("**Keep the current version.**", (run.dir / "handover.md").read_text(encoding="utf-8"))

    def test_the_text_critic_method_never_names_the_current_version(self) -> None:
        text = " ".join((base._SKILL / "references" / "text-critic.md").read_text(encoding="utf-8").lower().split())
        for word in ("incumbent", "current version", "keep current"):
            self.assertNotIn(word, text)
        self.assertIn("a variant may come with no direction contract", text)


if __name__ == "__main__":
    unittest.main()
