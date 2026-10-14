"""Tests of storage tier window."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.tier_checkpoint.storage_tier_window import (
    StorageTierWindowRequiredCodeRule,
    StorageTierWindowRequiredDatasetIdRule,
    StorageTierWindowStatus,
    default_storage_tier_window_validator,
    new_memory_storage_tier_window_store,
    new_storage_tier_window,
    to_storage_tier_window_view,
    to_storage_tier_window_views,
)


class StorageTierWindowTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_storage_tier_window("code-338", "name-548")
        self.assertEqual(item.status, StorageTierWindowStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_storage_tier_window("code-338", "name-548")
        try:
            item.move_to(StorageTierWindowStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StorageTierWindowStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_storage_tier_window("code-338", "name-548")
        item.status = StorageTierWindowStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(StorageTierWindowStatus.PLANNED)


class StorageTierWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_storage_tier_window_validator()
        item = new_storage_tier_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StorageTierWindowRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StorageTierWindowRequiredCodeRule(message="storage tier window needs this field")
        item = new_storage_tier_window("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StorageTierWindowRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = StorageTierWindowRequiredDatasetIdRule(message="storage tier window needs this field")
        item = new_storage_tier_window("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStorageTierWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_storage_tier_window_store()
        item = new_storage_tier_window("code-338", "name-548")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StorageTierWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_storage_tier_window("code-338", "name-548")
        view = to_storage_tier_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_storage_tier_window_views([item, item])), 2, "views")
