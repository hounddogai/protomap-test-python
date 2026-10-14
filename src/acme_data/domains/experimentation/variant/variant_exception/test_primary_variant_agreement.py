"""Tests of primary variant agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.variant_exception.primary_variant_agreement import (
    PrimaryVariantAgreementStatus,
    new_memory_primary_variant_agreement_store,
    new_primary_variant_agreement,
    to_primary_variant_agreement_view,
    to_primary_variant_agreement_views,
)


class PrimaryVariantAgreementTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_primary_variant_agreement("code-522", "label-718")
        self.assertEqual(item.status, PrimaryVariantAgreementStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_primary_variant_agreement("code-522", "label-718")
        try:
            item.move_to(PrimaryVariantAgreementStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryVariantAgreementStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_primary_variant_agreement("code-522", "label-718")
        item.status = PrimaryVariantAgreementStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryVariantAgreementStatus.DRAFT)


class MemoryPrimaryVariantAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_variant_agreement_store()
        item = new_primary_variant_agreement("code-522", "label-718")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryVariantAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_variant_agreement("code-522", "label-718")
        view = to_primary_variant_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_variant_agreement_views([item, item])), 2, "views")
