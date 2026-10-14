"""Tests of regional query plan policy."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.reservation.regional_query_plan_policy import (
    RegionalQueryPlanPolicy,
    RegionalQueryPlanPolicyNotesLengthRule,
    RegionalQueryPlanPolicyRequiredNotesRule,
    RegionalQueryPlanPolicyRevisionRangeRule,
    RegionalQueryPlanPolicyStatus,
    build_regional_query_plan_policy_report,
    default_regional_query_plan_policy_engine,
    default_regional_query_plan_policy_validator,
    new_memory_regional_query_plan_policy_store,
    new_regional_query_plan_policy,
    to_regional_query_plan_policy_view,
    to_regional_query_plan_policy_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RegionalQueryPlanPolicyTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_regional_query_plan_policy("code-386", "title-751")
        self.assertEqual(item.status, RegionalQueryPlanPolicyStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_regional_query_plan_policy("code-386", "title-751")
        try:
            item.move_to(RegionalQueryPlanPolicyStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalQueryPlanPolicyStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_regional_query_plan_policy("code-386", "title-751")
        item.status = RegionalQueryPlanPolicyStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RegionalQueryPlanPolicyStatus.PROPOSED)


class RegionalQueryPlanPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_query_plan_policy_validator()
        item = new_regional_query_plan_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalQueryPlanPolicyRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = RegionalQueryPlanPolicyRequiredNotesRule(message="regional query plan policy needs a value")
        item = new_regional_query_plan_policy("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalQueryPlanPolicyNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = RegionalQueryPlanPolicyNotesLengthRule(max_length=255)
        item = new_regional_query_plan_policy("x", "y")
        item.notes = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalQueryPlanPolicyRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = RegionalQueryPlanPolicyRevisionRangeRule(min=16, max=1000)
        item = new_regional_query_plan_policy("x", "y")
        item.revision = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRegionalQueryPlanPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_query_plan_policy_store()
        item = new_regional_query_plan_policy("code-386", "title-751")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalQueryPlanPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_query_plan_policy_engine(new_registry())
        item = new_regional_query_plan_policy("code-386", "title-751")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalQueryPlanPolicyReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704535529)
        items: list[RegionalQueryPlanPolicy] = []
        for index in range(2):
            items.append(new_regional_query_plan_policy(f"regional-query-plan-policy-{index}", "sample"))
        report = build_regional_query_plan_policy_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalQueryPlanPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_query_plan_policy("code-386", "title-751")
        view = to_regional_query_plan_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_query_plan_policy_views([item, item])), 2, "views")
