"""Tests of masking rule window."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.preference.masking_rule_window import (
    MaskingRuleWindowStatus,
    default_masking_rule_window_engine,
    new_masking_rule_window,
    new_memory_masking_rule_window_store,
    to_masking_rule_window_view,
    to_masking_rule_window_views,
)
from acme_data.kit.flags import new_registry


class MaskingRuleWindowTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_masking_rule_window("code-349", "title-31")
        self.assertEqual(item.status, MaskingRuleWindowStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_masking_rule_window("code-349", "title-31")
        try:
            item.move_to(MaskingRuleWindowStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MaskingRuleWindowStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_masking_rule_window("code-349", "title-31")
        item.status = MaskingRuleWindowStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(MaskingRuleWindowStatus.PROPOSED)


class MemoryMaskingRuleWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_masking_rule_window_store()
        item = new_masking_rule_window("code-349", "title-31")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MaskingRuleWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_masking_rule_window_engine(new_registry())
        item = new_masking_rule_window("code-349", "title-31")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MaskingRuleWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_masking_rule_window("code-349", "title-31")
        view = to_masking_rule_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_masking_rule_window_views([item, item])), 2, "views")
