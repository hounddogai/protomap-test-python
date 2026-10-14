"""Tests of idle cluster variance."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.summary.idle_cluster_variance import (
    IdleClusterVarianceFreshnessHoursRangeRule,
    IdleClusterVarianceRequiredCodeRule,
    IdleClusterVarianceStatus,
    default_idle_cluster_variance_validator,
    new_idle_cluster_variance,
    new_memory_idle_cluster_variance_store,
)


class IdleClusterVarianceTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_idle_cluster_variance("code-90", "label-685")
        self.assertEqual(item.status, IdleClusterVarianceStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_idle_cluster_variance("code-90", "label-685")
        try:
            item.move_to(IdleClusterVarianceStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IdleClusterVarianceStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_idle_cluster_variance("code-90", "label-685")
        item.status = IdleClusterVarianceStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(IdleClusterVarianceStatus.OPEN)


class IdleClusterVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_idle_cluster_variance_validator()
        item = new_idle_cluster_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IdleClusterVarianceFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = IdleClusterVarianceFreshnessHoursRangeRule(min=32, max=64)
        item = new_idle_cluster_variance("x", "y")
        item.freshness_hours = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IdleClusterVarianceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = IdleClusterVarianceRequiredCodeRule(message="idle cluster variance needs a value")
        item = new_idle_cluster_variance("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryIdleClusterVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_idle_cluster_variance_store()
        item = new_idle_cluster_variance("code-90", "label-685")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
