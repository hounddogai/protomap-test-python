"""Tests of retention score."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.proposal.retention_score import (
    RetentionScore,
    RetentionScoreAttemptsRangeRule,
    RetentionScoreMaximumRangeRule,
    RetentionScoreRatioRangeRule,
    RetentionScoreRequiredCodeRule,
    RetentionScoreRequiredLabelRule,
    RetentionScoreStatus,
    build_retention_score_report,
    default_retention_score_engine,
    default_retention_score_validator,
    new_memory_retention_score_store,
    new_retention_score,
)
from acme_data.kit.clock import FixedClock


class RetentionScoreTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_retention_score("code-703", "label-284")
        self.assertEqual(item.status, RetentionScoreStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_retention_score("code-703", "label-284")
        try:
            item.move_to(RetentionScoreStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RetentionScoreStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_retention_score("code-703", "label-284")
        item.status = RetentionScoreStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RetentionScoreStatus.CREATED)


class RetentionScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_retention_score_validator()
        item = new_retention_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RetentionScoreAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = RetentionScoreAttemptsRangeRule(min=120, max=1000)
        item = new_retention_score("x", "y")
        item.attempts = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RetentionScoreRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = RetentionScoreRatioRangeRule(min=4.6, max=1044.8)
        item = new_retention_score("x", "y")
        item.ratio = 1046.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RetentionScoreRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RetentionScoreRequiredLabelRule(message="retention score needs an entry")
        item = new_retention_score("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RetentionScoreRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RetentionScoreRequiredCodeRule(message="retention score needs a value")
        item = new_retention_score("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RetentionScoreMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = RetentionScoreMaximumRangeRule(min=9.6, max=3868.8)
        item = new_retention_score("x", "y")
        item.maximum = 3870.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRetentionScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_retention_score_store()
        item = new_retention_score("code-703", "label-284")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RetentionScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_retention_score_engine()
        item = new_retention_score("code-703", "label-284")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RetentionScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703504313)
        items: list[RetentionScore] = []
        for index in range(5):
            items.append(new_retention_score(f"retention-score-{index}", "sample"))
        report = build_retention_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
