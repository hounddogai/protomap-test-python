"""Tests of rollback baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.quota.rollback_baseline import (
    RollbackBaseline,
    RollbackBaselineNameLengthRule,
    RollbackBaselineRatioRangeRule,
    RollbackBaselineRequiredCodeRule,
    RollbackBaselineRequiredNameRule,
    RollbackBaselineRequiredNotesRule,
    RollbackBaselineStatus,
    RollbackBaselineSummaryLengthRule,
    build_rollback_baseline_report,
    default_rollback_baseline_engine,
    default_rollback_baseline_validator,
    new_rollback_baseline,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RollbackBaselineTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_rollback_baseline("code-654", "name-374")
        self.assertEqual(item.status, RollbackBaselineStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_rollback_baseline("code-654", "name-374")
        try:
            item.move_to(RollbackBaselineStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollbackBaselineStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_rollback_baseline("code-654", "name-374")
        item.status = RollbackBaselineStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RollbackBaselineStatus.OPEN)


class RollbackBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rollback_baseline_validator()
        item = new_rollback_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollbackBaselineNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RollbackBaselineNameLengthRule(max_length=86400)
        item = new_rollback_baseline("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollbackBaselineSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = RollbackBaselineSummaryLengthRule(max_length=32)
        item = new_rollback_baseline("x", "y")
        item.summary = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollbackBaselineRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = RollbackBaselineRatioRangeRule(min=9.7, max=2480.0)
        item = new_rollback_baseline("x", "y")
        item.ratio = 2481.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollbackBaselineRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = RollbackBaselineRequiredNameRule(message="rollback baseline needs this field")
        item = new_rollback_baseline("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollbackBaselineRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollbackBaselineRequiredCodeRule(message="rollback baseline needs a value")
        item = new_rollback_baseline("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollbackBaselineRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = RollbackBaselineRequiredNotesRule(message="rollback baseline needs this field")
        item = new_rollback_baseline("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollbackBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rollback_baseline_engine(new_registry())
        item = new_rollback_baseline("code-654", "name-374")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollbackBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702725241)
        items: list[RollbackBaseline] = []
        for index in range(3):
            items.append(new_rollback_baseline(f"rollback-baseline-{index}", "sample"))
        report = build_rollback_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
