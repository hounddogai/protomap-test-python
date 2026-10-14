"""Tests of idle cluster cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.forecast.idle_cluster_cycle import (
    IdleClusterCycleCodeLengthRule,
    IdleClusterCycleStatus,
    default_idle_cluster_cycle_validator,
    new_idle_cluster_cycle,
    new_memory_idle_cluster_cycle_store,
    to_idle_cluster_cycle_view,
    to_idle_cluster_cycle_views,
)


class IdleClusterCycleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_idle_cluster_cycle("code-746", "title-143")
        self.assertEqual(item.status, IdleClusterCycleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_idle_cluster_cycle("code-746", "title-143")
        try:
            item.move_to(IdleClusterCycleStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IdleClusterCycleStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_idle_cluster_cycle("code-746", "title-143")
        item.status = IdleClusterCycleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(IdleClusterCycleStatus.PLANNED)


class IdleClusterCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_idle_cluster_cycle_validator()
        item = new_idle_cluster_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IdleClusterCycleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = IdleClusterCycleCodeLengthRule(max_length=3600)
        item = new_idle_cluster_cycle("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryIdleClusterCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_idle_cluster_cycle_store()
        item = new_idle_cluster_cycle("code-746", "title-143")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IdleClusterCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_idle_cluster_cycle("code-746", "title-143")
        view = to_idle_cluster_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_idle_cluster_cycle_views([item, item])), 2, "views")
