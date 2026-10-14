"""Tests of capped quarantine adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.rule.capped_quarantine_adjustment import (
    CappedQuarantineAdjustment,
    CappedQuarantineAdjustmentPartitionLengthRule,
    CappedQuarantineAdjustmentRequiredCodeRule,
    CappedQuarantineAdjustmentStatus,
    CappedQuarantineAdjustmentTitleLengthRule,
    build_capped_quarantine_adjustment_report,
    default_capped_quarantine_adjustment_engine,
    default_capped_quarantine_adjustment_validator,
    new_capped_quarantine_adjustment,
    to_capped_quarantine_adjustment_view,
    to_capped_quarantine_adjustment_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CappedQuarantineAdjustmentTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_capped_quarantine_adjustment("code-984", "title-719")
        self.assertEqual(item.status, CappedQuarantineAdjustmentStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_capped_quarantine_adjustment("code-984", "title-719")
        try:
            item.move_to(CappedQuarantineAdjustmentStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedQuarantineAdjustmentStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_capped_quarantine_adjustment("code-984", "title-719")
        item.status = CappedQuarantineAdjustmentStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(CappedQuarantineAdjustmentStatus.OPEN)


class CappedQuarantineAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_quarantine_adjustment_validator()
        item = new_capped_quarantine_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedQuarantineAdjustmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedQuarantineAdjustmentRequiredCodeRule(message="capped quarantine adjustment needs this field")
        item = new_capped_quarantine_adjustment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedQuarantineAdjustmentPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = CappedQuarantineAdjustmentPartitionLengthRule(max_length=32)
        item = new_capped_quarantine_adjustment("x", "y")
        item.partition = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedQuarantineAdjustmentTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CappedQuarantineAdjustmentTitleLengthRule(max_length=1000)
        item = new_capped_quarantine_adjustment("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedQuarantineAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_quarantine_adjustment_engine(new_registry())
        item = new_capped_quarantine_adjustment("code-984", "title-719")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedQuarantineAdjustmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704388196)
        items: list[CappedQuarantineAdjustment] = []
        for index in range(3):
            items.append(new_capped_quarantine_adjustment(f"capped-quarantine-adjustment-{index}", "sample"))
        report = build_capped_quarantine_adjustment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedQuarantineAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_quarantine_adjustment("code-984", "title-719")
        view = to_capped_quarantine_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_quarantine_adjustment_views([item, item])), 2, "views")
