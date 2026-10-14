"""Tests of seasonal tag policy tier."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.adaptive_policy_mapping.seasonal_tag_policy_tier import (
    SeasonalTagPolicyTierStatus,
    new_memory_seasonal_tag_policy_tier_store,
    new_seasonal_tag_policy_tier,
)


class SeasonalTagPolicyTierTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_seasonal_tag_policy_tier("code-80", "title-514")
        self.assertEqual(item.status, SeasonalTagPolicyTierStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_seasonal_tag_policy_tier("code-80", "title-514")
        try:
            item.move_to(SeasonalTagPolicyTierStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalTagPolicyTierStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_seasonal_tag_policy_tier("code-80", "title-514")
        item.status = SeasonalTagPolicyTierStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalTagPolicyTierStatus.REQUESTED)


class MemorySeasonalTagPolicyTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_tag_policy_tier_store()
        item = new_seasonal_tag_policy_tier("code-80", "title-514")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
