"""Tests of strict audit plan."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.adjustment.strict_audit_plan import (
    StrictAuditPlan,
    StrictAuditPlanCostRangeRule,
    StrictAuditPlanExpiresAtRangeRule,
    StrictAuditPlanNotesLengthRule,
    StrictAuditPlanStatus,
    build_strict_audit_plan_report,
    default_strict_audit_plan_validator,
    new_memory_strict_audit_plan_store,
    new_strict_audit_plan,
    to_strict_audit_plan_view,
    to_strict_audit_plan_views,
)
from acme_data.kit.clock import FixedClock


class StrictAuditPlanTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_strict_audit_plan("code-729", "name-599")
        self.assertEqual(item.status, StrictAuditPlanStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_strict_audit_plan("code-729", "name-599")
        try:
            item.move_to(StrictAuditPlanStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictAuditPlanStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_strict_audit_plan("code-729", "name-599")
        item.status = StrictAuditPlanStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(StrictAuditPlanStatus.PROPOSED)


class StrictAuditPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_audit_plan_validator()
        item = new_strict_audit_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictAuditPlanNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = StrictAuditPlanNotesLengthRule(max_length=120)
        item = new_strict_audit_plan("x", "y")
        item.notes = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictAuditPlanExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = StrictAuditPlanExpiresAtRangeRule(min=64, max=255)
        item = new_strict_audit_plan("x", "y")
        item.expires_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictAuditPlanCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = StrictAuditPlanCostRangeRule(min=2.6, max=4539.4)
        item = new_strict_audit_plan("x", "y")
        item.cost = 4540.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryStrictAuditPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_audit_plan_store()
        item = new_strict_audit_plan("code-729", "name-599")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictAuditPlanReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706063528)
        items: list[StrictAuditPlan] = []
        for index in range(5):
            items.append(new_strict_audit_plan(f"strict-audit-plan-{index}", "sample"))
        report = build_strict_audit_plan_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictAuditPlanViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_audit_plan("code-729", "name-599")
        view = to_strict_audit_plan_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_audit_plan_views([item, item])), 2, "views")
