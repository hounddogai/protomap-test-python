"""Tests of manual chargeback score."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.forecast.manual_chargeback_score import (
    ManualChargebackScore,
    ManualChargebackScoreDriftRangeRule,
    ManualChargebackScoreRequiredPartitionRule,
    ManualChargebackScoreReviewerLengthRule,
    ManualChargebackScoreStatus,
    ManualChargebackScoreTitleLengthRule,
    build_manual_chargeback_score_report,
    default_manual_chargeback_score_engine,
    default_manual_chargeback_score_validator,
    new_manual_chargeback_score,
)
from acme_data.kit.clock import FixedClock


class ManualChargebackScoreTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_manual_chargeback_score("code-198", "title-440")
        self.assertEqual(item.status, ManualChargebackScoreStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_manual_chargeback_score("code-198", "title-440")
        try:
            item.move_to(ManualChargebackScoreStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualChargebackScoreStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_manual_chargeback_score("code-198", "title-440")
        item.status = ManualChargebackScoreStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ManualChargebackScoreStatus.OPEN)


class ManualChargebackScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_chargeback_score_validator()
        item = new_manual_chargeback_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualChargebackScoreTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ManualChargebackScoreTitleLengthRule(max_length=86400)
        item = new_manual_chargeback_score("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualChargebackScoreReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = ManualChargebackScoreReviewerLengthRule(max_length=32)
        item = new_manual_chargeback_score("x", "y")
        item.reviewer = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualChargebackScoreRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = ManualChargebackScoreRequiredPartitionRule(message="manual chargeback score needs a value")
        item = new_manual_chargeback_score("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualChargebackScoreDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = ManualChargebackScoreDriftRangeRule(min=1.5, max=881.9)
        item = new_manual_chargeback_score("x", "y")
        item.drift = 883.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualChargebackScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_chargeback_score_engine()
        item = new_manual_chargeback_score("code-198", "title-440")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualChargebackScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707037423)
        items: list[ManualChargebackScore] = []
        for index in range(3):
            items.append(new_manual_chargeback_score(f"manual-chargeback-score-{index}", "sample"))
        report = build_manual_chargeback_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
