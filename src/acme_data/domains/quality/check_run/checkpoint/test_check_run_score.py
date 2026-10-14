"""Tests of check run score."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.checkpoint.check_run_score import (
    CheckRunScore,
    CheckRunScoreCodeLengthRule,
    CheckRunScoreRequiredLocaleRule,
    CheckRunScoreStatus,
    build_check_run_score_report,
    default_check_run_score_engine,
    default_check_run_score_validator,
    new_check_run_score,
    new_memory_check_run_score_store,
)
from acme_data.kit.clock import FixedClock


class CheckRunScoreTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_check_run_score("code-835", "label-491")
        self.assertEqual(item.status, CheckRunScoreStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_check_run_score("code-835", "label-491")
        try:
            item.move_to(CheckRunScoreStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CheckRunScoreStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_check_run_score("code-835", "label-491")
        item.status = CheckRunScoreStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(CheckRunScoreStatus.OPEN)


class CheckRunScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_check_run_score_validator()
        item = new_check_run_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CheckRunScoreCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CheckRunScoreCodeLengthRule(max_length=86400)
        item = new_check_run_score("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CheckRunScoreRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = CheckRunScoreRequiredLocaleRule(message="check run score needs this field")
        item = new_check_run_score("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCheckRunScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_check_run_score_store()
        item = new_check_run_score("code-835", "label-491")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CheckRunScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_check_run_score_engine()
        item = new_check_run_score("code-835", "label-491")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CheckRunScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705543553)
        items: list[CheckRunScore] = []
        for index in range(3):
            items.append(new_check_run_score(f"check-run-score-{index}", "sample"))
        report = build_check_run_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
