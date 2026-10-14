"""Tests of weighted domain override."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.domain_slot.weighted_domain_override import (
    WeightedDomainOverrideStatus,
    new_memory_weighted_domain_override_store,
    new_weighted_domain_override,
)


class WeightedDomainOverrideTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_weighted_domain_override("code-338", "title-23")
        self.assertEqual(item.status, WeightedDomainOverrideStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_weighted_domain_override("code-338", "title-23")
        try:
            item.move_to(WeightedDomainOverrideStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedDomainOverrideStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_weighted_domain_override("code-338", "title-23")
        item.status = WeightedDomainOverrideStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(WeightedDomainOverrideStatus.OPEN)


class MemoryWeightedDomainOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_domain_override_store()
        item = new_weighted_domain_override("code-338", "title-23")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
