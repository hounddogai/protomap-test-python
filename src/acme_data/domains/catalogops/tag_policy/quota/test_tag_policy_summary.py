"""Tests of tag policy summary."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.quota.tag_policy_summary import (
    TagPolicySummaryStatus,
    new_memory_tag_policy_summary_store,
    new_tag_policy_summary,
    to_tag_policy_summary_view,
    to_tag_policy_summary_views,
)


class TagPolicySummaryTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_tag_policy_summary("code-12", "name-233")
        self.assertEqual(item.status, TagPolicySummaryStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_tag_policy_summary("code-12", "name-233")
        try:
            item.move_to(TagPolicySummaryStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TagPolicySummaryStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_tag_policy_summary("code-12", "name-233")
        item.status = TagPolicySummaryStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(TagPolicySummaryStatus.REQUESTED)


class MemoryTagPolicySummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tag_policy_summary_store()
        item = new_tag_policy_summary("code-12", "name-233")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TagPolicySummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tag_policy_summary("code-12", "name-233")
        view = to_tag_policy_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tag_policy_summary_views([item, item])), 2, "views")
