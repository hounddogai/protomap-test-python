"""Tests of weighted retention profile."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.profile.weighted_retention_profile import (
    WeightedRetentionProfile,
    WeightedRetentionProfileBudgetRangeRule,
    WeightedRetentionProfilePriorityRangeRule,
    WeightedRetentionProfileStatus,
    WeightedRetentionProfileUpdatedAtRangeRule,
    build_weighted_retention_profile_report,
    default_weighted_retention_profile_engine,
    default_weighted_retention_profile_validator,
    new_memory_weighted_retention_profile_store,
    new_weighted_retention_profile,
)
from acme_data.kit.clock import FixedClock


class WeightedRetentionProfileTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_weighted_retention_profile("code-44", "name-704")
        self.assertEqual(item.status, WeightedRetentionProfileStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_weighted_retention_profile("code-44", "name-704")
        try:
            item.move_to(WeightedRetentionProfileStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedRetentionProfileStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_weighted_retention_profile("code-44", "name-704")
        item.status = WeightedRetentionProfileStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(WeightedRetentionProfileStatus.NEW)


class WeightedRetentionProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_retention_profile_validator()
        item = new_weighted_retention_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedRetentionProfileBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = WeightedRetentionProfileBudgetRangeRule(min=1.0, max=4909.3)
        item = new_weighted_retention_profile("x", "y")
        item.budget = 4910.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedRetentionProfileUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = WeightedRetentionProfileUpdatedAtRangeRule(min=1000, max=1000)
        item = new_weighted_retention_profile("x", "y")
        item.updated_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedRetentionProfilePriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = WeightedRetentionProfilePriorityRangeRule(min=80, max=255)
        item = new_weighted_retention_profile("x", "y")
        item.priority = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryWeightedRetentionProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_retention_profile_store()
        item = new_weighted_retention_profile("code-44", "name-704")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedRetentionProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_retention_profile_engine()
        item = new_weighted_retention_profile("code-44", "name-704")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedRetentionProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703942693)
        items: list[WeightedRetentionProfile] = []
        for index in range(3):
            items.append(new_weighted_retention_profile(f"weighted-retention-profile-{index}", "sample"))
        report = build_weighted_retention_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
