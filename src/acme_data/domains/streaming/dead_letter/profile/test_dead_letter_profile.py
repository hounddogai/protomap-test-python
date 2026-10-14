"""Tests of dead letter profile."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.profile.dead_letter_profile import (
    DeadLetterProfileStatus,
    default_dead_letter_profile_engine,
    new_dead_letter_profile,
    new_memory_dead_letter_profile_store,
    to_dead_letter_profile_view,
    to_dead_letter_profile_views,
)
from acme_data.kit.flags import new_registry


class DeadLetterProfileTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_dead_letter_profile("code-749", "name-604")
        self.assertEqual(item.status, DeadLetterProfileStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_dead_letter_profile("code-749", "name-604")
        try:
            item.move_to(DeadLetterProfileStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeadLetterProfileStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_dead_letter_profile("code-749", "name-604")
        item.status = DeadLetterProfileStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(DeadLetterProfileStatus.REQUESTED)


class MemoryDeadLetterProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dead_letter_profile_store()
        item = new_dead_letter_profile("code-749", "name-604")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeadLetterProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_dead_letter_profile_engine(new_registry())
        item = new_dead_letter_profile("code-749", "name-604")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DeadLetterProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_dead_letter_profile("code-749", "name-604")
        view = to_dead_letter_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_dead_letter_profile_views([item, item])), 2, "views")
