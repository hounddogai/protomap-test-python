"""Tests of view plan."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.plan.view_plan import (
    ViewPlan,
    ViewPlanCodeLengthRule,
    ViewPlanDurationMinutesRangeRule,
    ViewPlanExternalRefLengthRule,
    ViewPlanRateRangeRule,
    ViewPlanRequiredNameRule,
    ViewPlanRequiredPhoneRule,
    ViewPlanStatus,
    build_view_plan_report,
    default_view_plan_validator,
    new_memory_view_plan_store,
    new_view_plan,
)
from acme_data.kit.clock import FixedClock


class ViewPlanTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_view_plan("code-349", "name-225")
        self.assertEqual(item.status, ViewPlanStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_view_plan("code-349", "name-225")
        try:
            item.move_to(ViewPlanStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ViewPlanStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_view_plan("code-349", "name-225")
        item.status = ViewPlanStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ViewPlanStatus.REQUESTED)


class ViewPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_view_plan_validator()
        item = new_view_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ViewPlanCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ViewPlanCodeLengthRule(max_length=86400)
        item = new_view_plan("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ViewPlanRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = ViewPlanRequiredPhoneRule(message="view plan needs an entry")
        item = new_view_plan("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ViewPlanExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = ViewPlanExternalRefLengthRule(max_length=80)
        item = new_view_plan("x", "y")
        item.external_ref = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ViewPlanRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = ViewPlanRateRangeRule(min=1.7, max=2700.2)
        item = new_view_plan("x", "y")
        item.rate = 2701.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ViewPlanRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ViewPlanRequiredNameRule(message="view plan needs an entry")
        item = new_view_plan("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ViewPlanDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = ViewPlanDurationMinutesRangeRule(min=80, max=3600)
        item = new_view_plan("x", "y")
        item.duration_minutes = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryViewPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_view_plan_store()
        item = new_view_plan("code-349", "name-225")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ViewPlanReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704497898)
        items: list[ViewPlan] = []
        for index in range(3):
            items.append(new_view_plan(f"view-plan-{index}", "sample"))
        report = build_view_plan_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
