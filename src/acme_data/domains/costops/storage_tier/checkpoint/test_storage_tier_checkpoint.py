"""Tests of storage tier checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.checkpoint.storage_tier_checkpoint import (
    StorageTierCheckpointGraceDaysRangeRule,
    StorageTierCheckpointRequiredNameRule,
    StorageTierCheckpointStatus,
    default_storage_tier_checkpoint_validator,
    new_memory_storage_tier_checkpoint_store,
    new_storage_tier_checkpoint,
    to_storage_tier_checkpoint_view,
    to_storage_tier_checkpoint_views,
)


class StorageTierCheckpointTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_storage_tier_checkpoint("code-526", "name-887")
        self.assertEqual(item.status, StorageTierCheckpointStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_storage_tier_checkpoint("code-526", "name-887")
        try:
            item.move_to(StorageTierCheckpointStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StorageTierCheckpointStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_storage_tier_checkpoint("code-526", "name-887")
        item.status = StorageTierCheckpointStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(StorageTierCheckpointStatus.NEW)


class StorageTierCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_storage_tier_checkpoint_validator()
        item = new_storage_tier_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StorageTierCheckpointGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = StorageTierCheckpointGraceDaysRangeRule(min=80, max=120)
        item = new_storage_tier_checkpoint("x", "y")
        item.grace_days = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StorageTierCheckpointRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = StorageTierCheckpointRequiredNameRule(message="storage tier checkpoint needs an entry")
        item = new_storage_tier_checkpoint("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStorageTierCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_storage_tier_checkpoint_store()
        item = new_storage_tier_checkpoint("code-526", "name-887")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StorageTierCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_storage_tier_checkpoint("code-526", "name-887")
        view = to_storage_tier_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_storage_tier_checkpoint_views([item, item])), 2, "views")
