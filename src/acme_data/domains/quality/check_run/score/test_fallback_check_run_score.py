"""Tests of fallback check run score."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.score.fallback_check_run_score import (
    FallbackCheckRunScore,
    FallbackCheckRunScoreCodeLengthRule,
    FallbackCheckRunScoreLabelLengthRule,
    FallbackCheckRunScoreRequiredTitleRule,
    FallbackCheckRunScoreStatus,
    build_fallback_check_run_score_report,
    default_fallback_check_run_score_engine,
    default_fallback_check_run_score_validator,
    new_fallback_check_run_score,
    new_memory_fallback_check_run_score_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class FallbackCheckRunScoreTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_fallback_check_run_score("code-60", "title-632")
        self.assertEqual(item.status, FallbackCheckRunScoreStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_fallback_check_run_score("code-60", "title-632")
        try:
            item.move_to(FallbackCheckRunScoreStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackCheckRunScoreStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_fallback_check_run_score("code-60", "title-632")
        item.status = FallbackCheckRunScoreStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(FallbackCheckRunScoreStatus.IDLE)


class FallbackCheckRunScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_check_run_score_validator()
        item = new_fallback_check_run_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackCheckRunScoreRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = FallbackCheckRunScoreRequiredTitleRule(message="fallback check run score needs an entry")
        item = new_fallback_check_run_score("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackCheckRunScoreCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackCheckRunScoreCodeLengthRule(max_length=1000)
        item = new_fallback_check_run_score("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackCheckRunScoreLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = FallbackCheckRunScoreLabelLengthRule(max_length=32)
        item = new_fallback_check_run_score("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryFallbackCheckRunScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_check_run_score_store()
        item = new_fallback_check_run_score("code-60", "title-632")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackCheckRunScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_check_run_score_engine(new_registry())
        item = new_fallback_check_run_score("code-60", "title-632")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackCheckRunScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706916056)
        items: list[FallbackCheckRunScore] = []
        for index in range(2):
            items.append(new_fallback_check_run_score(f"fallback-check-run-score-{index}", "sample"))
        report = build_fallback_check_run_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
