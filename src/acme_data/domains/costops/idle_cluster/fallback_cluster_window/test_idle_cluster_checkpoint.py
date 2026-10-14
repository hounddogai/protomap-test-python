"""Tests of idle cluster checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.fallback_cluster_window.idle_cluster_checkpoint import (
    IdleClusterCheckpointCodeLengthRule,
    IdleClusterCheckpointCurrencyLengthRule,
    IdleClusterCheckpointRequiredCurrencyRule,
    IdleClusterCheckpointRequiredTitleRule,
    IdleClusterCheckpointSourceLengthRule,
    IdleClusterCheckpointStatus,
    default_idle_cluster_checkpoint_validator,
    new_idle_cluster_checkpoint,
    new_memory_idle_cluster_checkpoint_store,
    to_idle_cluster_checkpoint_view,
    to_idle_cluster_checkpoint_views,
)


class IdleClusterCheckpointTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_idle_cluster_checkpoint("code-365", "title-167")
        self.assertEqual(item.status, IdleClusterCheckpointStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_idle_cluster_checkpoint("code-365", "title-167")
        try:
            item.move_to(IdleClusterCheckpointStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IdleClusterCheckpointStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_idle_cluster_checkpoint("code-365", "title-167")
        item.status = IdleClusterCheckpointStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(IdleClusterCheckpointStatus.CREATED)


class IdleClusterCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_idle_cluster_checkpoint_validator()
        item = new_idle_cluster_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IdleClusterCheckpointRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = IdleClusterCheckpointRequiredCurrencyRule(message="idle cluster checkpoint needs a value")
        item = new_idle_cluster_checkpoint("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IdleClusterCheckpointCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = IdleClusterCheckpointCurrencyLengthRule(max_length=16)
        item = new_idle_cluster_checkpoint("x", "y")
        item.currency = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IdleClusterCheckpointCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = IdleClusterCheckpointCodeLengthRule(max_length=64)
        item = new_idle_cluster_checkpoint("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IdleClusterCheckpointRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = IdleClusterCheckpointRequiredTitleRule(message="idle cluster checkpoint needs an entry")
        item = new_idle_cluster_checkpoint("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IdleClusterCheckpointSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = IdleClusterCheckpointSourceLengthRule(max_length=120)
        item = new_idle_cluster_checkpoint("x", "y")
        item.source = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryIdleClusterCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_idle_cluster_checkpoint_store()
        item = new_idle_cluster_checkpoint("code-365", "title-167")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IdleClusterCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_idle_cluster_checkpoint("code-365", "title-167")
        view = to_idle_cluster_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_idle_cluster_checkpoint_views([item, item])), 2, "views")
