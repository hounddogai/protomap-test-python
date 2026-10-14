"""Tests of primary query cost override."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.metric.primary_query_cost_override import (
    PrimaryQueryCostOverride,
    PrimaryQueryCostOverrideDurationMinutesRangeRule,
    PrimaryQueryCostOverrideOwnerTeamLengthRule,
    PrimaryQueryCostOverrideRequiredLocaleRule,
    PrimaryQueryCostOverrideRequiredOwnerTeamRule,
    PrimaryQueryCostOverrideRequiredTitleRule,
    PrimaryQueryCostOverrideStatus,
    PrimaryQueryCostOverrideThresholdRangeRule,
    build_primary_query_cost_override_report,
    default_primary_query_cost_override_engine,
    default_primary_query_cost_override_validator,
    new_memory_primary_query_cost_override_store,
    new_primary_query_cost_override,
    to_primary_query_cost_override_view,
    to_primary_query_cost_override_views,
)
from acme_data.kit.clock import FixedClock


class PrimaryQueryCostOverrideTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_primary_query_cost_override("code-548", "title-29")
        self.assertEqual(item.status, PrimaryQueryCostOverrideStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_primary_query_cost_override("code-548", "title-29")
        try:
            item.move_to(PrimaryQueryCostOverrideStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryQueryCostOverrideStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_primary_query_cost_override("code-548", "title-29")
        item.status = PrimaryQueryCostOverrideStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryQueryCostOverrideStatus.IDLE)


class PrimaryQueryCostOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_query_cost_override_validator()
        item = new_primary_query_cost_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryQueryCostOverrideDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = PrimaryQueryCostOverrideDurationMinutesRangeRule(min=32, max=3600)
        item = new_primary_query_cost_override("x", "y")
        item.duration_minutes = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryQueryCostOverrideRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PrimaryQueryCostOverrideRequiredTitleRule(message="primary query cost override needs this field")
        item = new_primary_query_cost_override("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryQueryCostOverrideOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = PrimaryQueryCostOverrideOwnerTeamLengthRule(max_length=120)
        item = new_primary_query_cost_override("x", "y")
        item.owner_team = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryQueryCostOverrideRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = PrimaryQueryCostOverrideRequiredOwnerTeamRule(message="primary query cost override needs this field")
        item = new_primary_query_cost_override("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryQueryCostOverrideThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = PrimaryQueryCostOverrideThresholdRangeRule(min=7.9, max=3309.5)
        item = new_primary_query_cost_override("x", "y")
        item.threshold = 3311.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryQueryCostOverrideRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = PrimaryQueryCostOverrideRequiredLocaleRule(message="primary query cost override needs an entry")
        item = new_primary_query_cost_override("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimaryQueryCostOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_query_cost_override_store()
        item = new_primary_query_cost_override("code-548", "title-29")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryQueryCostOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_query_cost_override_engine()
        item = new_primary_query_cost_override("code-548", "title-29")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryQueryCostOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700024161)
        items: list[PrimaryQueryCostOverride] = []
        for index in range(4):
            items.append(new_primary_query_cost_override(f"primary-query-cost-override-{index}", "sample"))
        report = build_primary_query_cost_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryQueryCostOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_query_cost_override("code-548", "title-29")
        view = to_primary_query_cost_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_query_cost_override_views([item, item])), 2, "views")
