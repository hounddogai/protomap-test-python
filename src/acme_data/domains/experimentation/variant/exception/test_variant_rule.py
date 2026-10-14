"""Tests of variant rule."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.exception.variant_rule import (
    VariantRuleStatus,
    new_memory_variant_rule_store,
    new_variant_rule,
    to_variant_rule_view,
    to_variant_rule_views,
)


class VariantRuleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_variant_rule("code-527", "label-9")
        self.assertEqual(item.status, VariantRuleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_variant_rule("code-527", "label-9")
        try:
            item.move_to(VariantRuleStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, VariantRuleStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_variant_rule("code-527", "label-9")
        item.status = VariantRuleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(VariantRuleStatus.REQUESTED)


class MemoryVariantRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_variant_rule_store()
        item = new_variant_rule("code-527", "label-9")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class VariantRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_variant_rule("code-527", "label-9")
        view = to_variant_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_variant_rule_views([item, item])), 2, "views")
