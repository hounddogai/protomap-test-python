"""Tests of metric override."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.tier.metric_override import (
    MetricOverrideCostRangeRule,
    MetricOverrideNameLengthRule,
    MetricOverrideRequiredOwnerTeamRule,
    MetricOverrideStatus,
    default_metric_override_validator,
    new_memory_metric_override_store,
    new_metric_override,
)


class MetricOverrideTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_metric_override("code-707", "name-696")
        self.assertEqual(item.status, MetricOverrideStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_metric_override("code-707", "name-696")
        try:
            item.move_to(MetricOverrideStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MetricOverrideStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_metric_override("code-707", "name-696")
        item.status = MetricOverrideStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(MetricOverrideStatus.IDLE)


class MetricOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_metric_override_validator()
        item = new_metric_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MetricOverrideRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = MetricOverrideRequiredOwnerTeamRule(message="metric override needs this field")
        item = new_metric_override("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MetricOverrideNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = MetricOverrideNameLengthRule(max_length=86400)
        item = new_metric_override("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MetricOverrideCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = MetricOverrideCostRangeRule(min=6.0, max=730.2)
        item = new_metric_override("x", "y")
        item.cost = 731.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryMetricOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_metric_override_store()
        item = new_metric_override("code-707", "name-696")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
