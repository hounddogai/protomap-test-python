"""Tests of capped classification claim."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.claim.capped_classification_claim import (
    CappedClassificationClaimStatus,
    new_capped_classification_claim,
    to_capped_classification_claim_view,
    to_capped_classification_claim_views,
)


class CappedClassificationClaimTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_capped_classification_claim("code-119", "title-296")
        self.assertEqual(item.status, CappedClassificationClaimStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_capped_classification_claim("code-119", "title-296")
        try:
            item.move_to(CappedClassificationClaimStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedClassificationClaimStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_capped_classification_claim("code-119", "title-296")
        item.status = CappedClassificationClaimStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(CappedClassificationClaimStatus.PROPOSED)


class CappedClassificationClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_classification_claim("code-119", "title-296")
        view = to_capped_classification_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_classification_claim_views([item, item])), 2, "views")
