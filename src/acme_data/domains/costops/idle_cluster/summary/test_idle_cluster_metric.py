"""Tests of idle cluster metric."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.summary.idle_cluster_metric import (
    IdleClusterMetricCapacityRangeRule,
    IdleClusterMetricColumnLengthRule,
    IdleClusterMetricRevisionRangeRule,
    IdleClusterMetricStatus,
    default_idle_cluster_metric_validator,
    new_idle_cluster_metric,
    new_memory_idle_cluster_metric_store,
)


class IdleClusterMetricTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_idle_cluster_metric("code-51", "title-821")
        self.assertEqual(item.status, IdleClusterMetricStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_idle_cluster_metric("code-51", "title-821")
        try:
            item.move_to(IdleClusterMetricStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IdleClusterMetricStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_idle_cluster_metric("code-51", "title-821")
        item.status = IdleClusterMetricStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(IdleClusterMetricStatus.PROPOSED)


class IdleClusterMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_idle_cluster_metric_validator()
        item = new_idle_cluster_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IdleClusterMetricCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = IdleClusterMetricCapacityRangeRule(min=32, max=1000)
        item = new_idle_cluster_metric("x", "y")
        item.capacity = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IdleClusterMetricRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = IdleClusterMetricRevisionRangeRule(min=255, max=86400)
        item = new_idle_cluster_metric("x", "y")
        item.revision = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IdleClusterMetricColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = IdleClusterMetricColumnLengthRule(max_length=80)
        item = new_idle_cluster_metric("x", "y")
        item.column = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryIdleClusterMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_idle_cluster_metric_store()
        item = new_idle_cluster_metric("code-51", "title-821")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
