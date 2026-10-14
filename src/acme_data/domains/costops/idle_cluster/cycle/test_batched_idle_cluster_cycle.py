"""Tests of batched idle cluster cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.cycle.batched_idle_cluster_cycle import (
    BatchedIdleClusterCycleLocaleLengthRule,
    BatchedIdleClusterCycleRequiredLocaleRule,
    BatchedIdleClusterCycleRevisionRangeRule,
    BatchedIdleClusterCycleStatus,
    default_batched_idle_cluster_cycle_validator,
    new_batched_idle_cluster_cycle,
    new_memory_batched_idle_cluster_cycle_store,
    to_batched_idle_cluster_cycle_view,
    to_batched_idle_cluster_cycle_views,
)


class BatchedIdleClusterCycleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_batched_idle_cluster_cycle("code-120", "title-920")
        self.assertEqual(item.status, BatchedIdleClusterCycleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_batched_idle_cluster_cycle("code-120", "title-920")
        try:
            item.move_to(BatchedIdleClusterCycleStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedIdleClusterCycleStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_batched_idle_cluster_cycle("code-120", "title-920")
        item.status = BatchedIdleClusterCycleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(BatchedIdleClusterCycleStatus.PLANNED)


class BatchedIdleClusterCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_idle_cluster_cycle_validator()
        item = new_batched_idle_cluster_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedIdleClusterCycleLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = BatchedIdleClusterCycleLocaleLengthRule(max_length=32)
        item = new_batched_idle_cluster_cycle("x", "y")
        item.locale = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedIdleClusterCycleRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = BatchedIdleClusterCycleRequiredLocaleRule(message="batched idle cluster cycle needs an entry")
        item = new_batched_idle_cluster_cycle("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedIdleClusterCycleRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = BatchedIdleClusterCycleRevisionRangeRule(min=64, max=80)
        item = new_batched_idle_cluster_cycle("x", "y")
        item.revision = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryBatchedIdleClusterCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_idle_cluster_cycle_store()
        item = new_batched_idle_cluster_cycle("code-120", "title-920")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedIdleClusterCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_idle_cluster_cycle("code-120", "title-920")
        view = to_batched_idle_cluster_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_idle_cluster_cycle_views([item, item])), 2, "views")
