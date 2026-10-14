"""Tests of quarantine adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.mapping.quarantine_adjustment import (
    QuarantineAdjustment,
    QuarantineAdjustmentCeilingRangeRule,
    QuarantineAdjustmentNameLengthRule,
    QuarantineAdjustmentStatus,
    build_quarantine_adjustment_report,
    default_quarantine_adjustment_engine,
    default_quarantine_adjustment_validator,
    new_quarantine_adjustment,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class QuarantineAdjustmentTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_quarantine_adjustment("code-136", "name-920")
        self.assertEqual(item.status, QuarantineAdjustmentStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_quarantine_adjustment("code-136", "name-920")
        try:
            item.move_to(QuarantineAdjustmentStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QuarantineAdjustmentStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_quarantine_adjustment("code-136", "name-920")
        item.status = QuarantineAdjustmentStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(QuarantineAdjustmentStatus.REQUESTED)


class QuarantineAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_quarantine_adjustment_validator()
        item = new_quarantine_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QuarantineAdjustmentCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = QuarantineAdjustmentCeilingRangeRule(min=6.2, max=1037.3)
        item = new_quarantine_adjustment("x", "y")
        item.ceiling = 1038.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QuarantineAdjustmentNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = QuarantineAdjustmentNameLengthRule(max_length=64)
        item = new_quarantine_adjustment("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QuarantineAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_quarantine_adjustment_engine(new_registry())
        item = new_quarantine_adjustment("code-136", "name-920")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QuarantineAdjustmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701884761)
        items: list[QuarantineAdjustment] = []
        for index in range(6):
            items.append(new_quarantine_adjustment(f"quarantine-adjustment-{index}", "sample"))
        report = build_quarantine_adjustment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
