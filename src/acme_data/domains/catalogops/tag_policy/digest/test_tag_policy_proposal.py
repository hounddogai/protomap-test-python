"""Tests of tag policy proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.digest.tag_policy_proposal import (
    TagPolicyProposalStatus,
    new_memory_tag_policy_proposal_store,
    new_tag_policy_proposal,
    to_tag_policy_proposal_view,
    to_tag_policy_proposal_views,
)


class TagPolicyProposalTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_tag_policy_proposal("code-310", "label-282")
        self.assertEqual(item.status, TagPolicyProposalStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_tag_policy_proposal("code-310", "label-282")
        try:
            item.move_to(TagPolicyProposalStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TagPolicyProposalStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_tag_policy_proposal("code-310", "label-282")
        item.status = TagPolicyProposalStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(TagPolicyProposalStatus.PLANNED)


class MemoryTagPolicyProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tag_policy_proposal_store()
        item = new_tag_policy_proposal("code-310", "label-282")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TagPolicyProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tag_policy_proposal("code-310", "label-282")
        view = to_tag_policy_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tag_policy_proposal_views([item, item])), 2, "views")
