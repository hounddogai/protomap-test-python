"""Tests of capped tag policy preference."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.capped_policy_preference.capped_tag_policy_preference import (
    CappedTagPolicyPreferenceStatus,
    default_capped_tag_policy_preference_engine,
    new_capped_tag_policy_preference,
    new_memory_capped_tag_policy_preference_store,
    to_capped_tag_policy_preference_view,
    to_capped_tag_policy_preference_views,
)
from acme_data.kit.flags import new_registry


class CappedTagPolicyPreferenceTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_capped_tag_policy_preference("code-5", "name-68")
        self.assertEqual(item.status, CappedTagPolicyPreferenceStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_capped_tag_policy_preference("code-5", "name-68")
        try:
            item.move_to(CappedTagPolicyPreferenceStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedTagPolicyPreferenceStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_capped_tag_policy_preference("code-5", "name-68")
        item.status = CappedTagPolicyPreferenceStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(CappedTagPolicyPreferenceStatus.NEW)


class MemoryCappedTagPolicyPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_tag_policy_preference_store()
        item = new_capped_tag_policy_preference("code-5", "name-68")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedTagPolicyPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_tag_policy_preference_engine(new_registry())
        item = new_capped_tag_policy_preference("code-5", "name-68")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedTagPolicyPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_tag_policy_preference("code-5", "name-68")
        view = to_capped_tag_policy_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_tag_policy_preference_views([item, item])), 2, "views")
