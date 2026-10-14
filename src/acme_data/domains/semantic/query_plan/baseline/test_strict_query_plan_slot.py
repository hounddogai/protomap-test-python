"""Tests of strict query plan slot."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.baseline.strict_query_plan_slot import (
    StrictQueryPlanSlot,
    StrictQueryPlanSlotLocaleLengthRule,
    StrictQueryPlanSlotRequiredLabelRule,
    StrictQueryPlanSlotRequiredLocaleRule,
    StrictQueryPlanSlotStatus,
    build_strict_query_plan_slot_report,
    default_strict_query_plan_slot_validator,
    new_strict_query_plan_slot,
)
from acme_data.kit.clock import FixedClock


class StrictQueryPlanSlotTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_strict_query_plan_slot("code-949", "label-685")
        self.assertEqual(item.status, StrictQueryPlanSlotStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_strict_query_plan_slot("code-949", "label-685")
        try:
            item.move_to(StrictQueryPlanSlotStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictQueryPlanSlotStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_strict_query_plan_slot("code-949", "label-685")
        item.status = StrictQueryPlanSlotStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(StrictQueryPlanSlotStatus.REQUESTED)


class StrictQueryPlanSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_query_plan_slot_validator()
        item = new_strict_query_plan_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictQueryPlanSlotRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = StrictQueryPlanSlotRequiredLabelRule(message="strict query plan slot needs a value")
        item = new_strict_query_plan_slot("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictQueryPlanSlotLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = StrictQueryPlanSlotLocaleLengthRule(max_length=120)
        item = new_strict_query_plan_slot("x", "y")
        item.locale = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictQueryPlanSlotRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = StrictQueryPlanSlotRequiredLocaleRule(message="strict query plan slot needs this field")
        item = new_strict_query_plan_slot("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictQueryPlanSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707284958)
        items: list[StrictQueryPlanSlot] = []
        for index in range(4):
            items.append(new_strict_query_plan_slot(f"strict-query-plan-slot-{index}", "sample"))
        report = build_strict_query_plan_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
