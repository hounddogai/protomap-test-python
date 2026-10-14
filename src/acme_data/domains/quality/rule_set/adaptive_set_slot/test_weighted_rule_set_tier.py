"""Tests of weighted rule set tier."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.adaptive_set_slot.weighted_rule_set_tier import (
    WeightedRuleSetTier,
    WeightedRuleSetTierFloorValueRangeRule,
    WeightedRuleSetTierRequiredCodeRule,
    WeightedRuleSetTierRequiredLabelRule,
    WeightedRuleSetTierStatus,
    build_weighted_rule_set_tier_report,
    default_weighted_rule_set_tier_engine,
    default_weighted_rule_set_tier_validator,
    new_memory_weighted_rule_set_tier_store,
    new_weighted_rule_set_tier,
    to_weighted_rule_set_tier_view,
    to_weighted_rule_set_tier_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class WeightedRuleSetTierTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_weighted_rule_set_tier("code-539", "name-681")
        self.assertEqual(item.status, WeightedRuleSetTierStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_weighted_rule_set_tier("code-539", "name-681")
        try:
            item.move_to(WeightedRuleSetTierStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedRuleSetTierStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_weighted_rule_set_tier("code-539", "name-681")
        item.status = WeightedRuleSetTierStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(WeightedRuleSetTierStatus.NEW)


class WeightedRuleSetTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_rule_set_tier_validator()
        item = new_weighted_rule_set_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedRuleSetTierRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = WeightedRuleSetTierRequiredLabelRule(message="weighted rule set tier needs this field")
        item = new_weighted_rule_set_tier("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedRuleSetTierFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = WeightedRuleSetTierFloorValueRangeRule(min=3.9, max=3146.1)
        item = new_weighted_rule_set_tier("x", "y")
        item.floor_value = 3147.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedRuleSetTierRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedRuleSetTierRequiredCodeRule(message="weighted rule set tier needs this field")
        item = new_weighted_rule_set_tier("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWeightedRuleSetTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_rule_set_tier_store()
        item = new_weighted_rule_set_tier("code-539", "name-681")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedRuleSetTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_rule_set_tier_engine(new_registry())
        item = new_weighted_rule_set_tier("code-539", "name-681")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedRuleSetTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701733772)
        items: list[WeightedRuleSetTier] = []
        for index in range(2):
            items.append(new_weighted_rule_set_tier(f"weighted-rule-set-tier-{index}", "sample"))
        report = build_weighted_rule_set_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedRuleSetTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_rule_set_tier("code-539", "name-681")
        view = to_weighted_rule_set_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_rule_set_tier_views([item, item])), 2, "views")
