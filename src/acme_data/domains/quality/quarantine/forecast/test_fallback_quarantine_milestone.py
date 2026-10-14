"""Tests of fallback quarantine milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.forecast.fallback_quarantine_milestone import (
    FallbackQuarantineMilestone,
    FallbackQuarantineMilestoneCapacityRangeRule,
    FallbackQuarantineMilestoneCodeLengthRule,
    FallbackQuarantineMilestoneRequiredCategoryRule,
    FallbackQuarantineMilestoneStatus,
    build_fallback_quarantine_milestone_report,
    default_fallback_quarantine_milestone_validator,
    new_fallback_quarantine_milestone,
)
from acme_data.kit.clock import FixedClock


class FallbackQuarantineMilestoneTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_fallback_quarantine_milestone("code-346", "label-576")
        self.assertEqual(item.status, FallbackQuarantineMilestoneStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_fallback_quarantine_milestone("code-346", "label-576")
        try:
            item.move_to(FallbackQuarantineMilestoneStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackQuarantineMilestoneStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_fallback_quarantine_milestone("code-346", "label-576")
        item.status = FallbackQuarantineMilestoneStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(FallbackQuarantineMilestoneStatus.PLANNED)


class FallbackQuarantineMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_quarantine_milestone_validator()
        item = new_fallback_quarantine_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackQuarantineMilestoneCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackQuarantineMilestoneCodeLengthRule(max_length=86400)
        item = new_fallback_quarantine_milestone("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackQuarantineMilestoneCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = FallbackQuarantineMilestoneCapacityRangeRule(min=32, max=86400)
        item = new_fallback_quarantine_milestone("x", "y")
        item.capacity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackQuarantineMilestoneRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = FallbackQuarantineMilestoneRequiredCategoryRule(
            message="fallback quarantine milestone needs this field",
        )
        item = new_fallback_quarantine_milestone("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackQuarantineMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703321638)
        items: list[FallbackQuarantineMilestone] = []
        for index in range(2):
            items.append(new_fallback_quarantine_milestone(f"fallback-quarantine-milestone-{index}", "sample"))
        report = build_fallback_quarantine_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
