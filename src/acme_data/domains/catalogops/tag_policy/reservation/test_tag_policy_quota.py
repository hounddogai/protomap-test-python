"""Tests of tag policy quota."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.reservation.tag_policy_quota import (
    TagPolicyQuotaStatus,
    default_tag_policy_quota_engine,
    new_memory_tag_policy_quota_store,
    new_tag_policy_quota,
    to_tag_policy_quota_view,
    to_tag_policy_quota_views,
)
from acme_data.kit.flags import new_registry


class TagPolicyQuotaTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_tag_policy_quota("code-154", "title-191")
        self.assertEqual(item.status, TagPolicyQuotaStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_tag_policy_quota("code-154", "title-191")
        try:
            item.move_to(TagPolicyQuotaStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TagPolicyQuotaStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_tag_policy_quota("code-154", "title-191")
        item.status = TagPolicyQuotaStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(TagPolicyQuotaStatus.OPEN)


class MemoryTagPolicyQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tag_policy_quota_store()
        item = new_tag_policy_quota("code-154", "title-191")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TagPolicyQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tag_policy_quota_engine(new_registry())
        item = new_tag_policy_quota("code-154", "title-191")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TagPolicyQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tag_policy_quota("code-154", "title-191")
        view = to_tag_policy_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tag_policy_quota_views([item, item])), 2, "views")
