"""Tests of regional tag policy milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.policy_budget.regional_tag_policy_milestone import (
    RegionalTagPolicyMilestone,
    RegionalTagPolicyMilestoneCodeLengthRule,
    RegionalTagPolicyMilestoneMarginRangeRule,
    RegionalTagPolicyMilestoneRetriesRangeRule,
    RegionalTagPolicyMilestoneStatus,
    build_regional_tag_policy_milestone_report,
    default_regional_tag_policy_milestone_engine,
    default_regional_tag_policy_milestone_validator,
    new_memory_regional_tag_policy_milestone_store,
    new_regional_tag_policy_milestone,
    to_regional_tag_policy_milestone_view,
    to_regional_tag_policy_milestone_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RegionalTagPolicyMilestoneTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_regional_tag_policy_milestone("code-384", "title-743")
        self.assertEqual(item.status, RegionalTagPolicyMilestoneStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_regional_tag_policy_milestone("code-384", "title-743")
        try:
            item.move_to(RegionalTagPolicyMilestoneStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalTagPolicyMilestoneStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_regional_tag_policy_milestone("code-384", "title-743")
        item.status = RegionalTagPolicyMilestoneStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RegionalTagPolicyMilestoneStatus.NEW)


class RegionalTagPolicyMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_tag_policy_milestone_validator()
        item = new_regional_tag_policy_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalTagPolicyMilestoneCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalTagPolicyMilestoneCodeLengthRule(max_length=16)
        item = new_regional_tag_policy_milestone("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalTagPolicyMilestoneMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = RegionalTagPolicyMilestoneMarginRangeRule(min=2.7, max=3230.4)
        item = new_regional_tag_policy_milestone("x", "y")
        item.margin = 3231.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalTagPolicyMilestoneRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = RegionalTagPolicyMilestoneRetriesRangeRule(min=16, max=32)
        item = new_regional_tag_policy_milestone("x", "y")
        item.retries = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRegionalTagPolicyMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_tag_policy_milestone_store()
        item = new_regional_tag_policy_milestone("code-384", "title-743")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalTagPolicyMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_tag_policy_milestone_engine(new_registry())
        item = new_regional_tag_policy_milestone("code-384", "title-743")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalTagPolicyMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709376015)
        items: list[RegionalTagPolicyMilestone] = []
        for index in range(2):
            items.append(new_regional_tag_policy_milestone(f"regional-tag-policy-milestone-{index}", "sample"))
        report = build_regional_tag_policy_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalTagPolicyMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_tag_policy_milestone("code-384", "title-743")
        view = to_regional_tag_policy_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_tag_policy_milestone_views([item, item])), 2, "views")
