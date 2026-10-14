"""Tests of profile plan."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.schedule.profile_plan import (
    ProfilePlanStatus,
    default_profile_plan_engine,
    new_memory_profile_plan_store,
    new_profile_plan,
)


class ProfilePlanTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_profile_plan("code-514", "label-453")
        self.assertEqual(item.status, ProfilePlanStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_profile_plan("code-514", "label-453")
        try:
            item.move_to(ProfilePlanStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ProfilePlanStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_profile_plan("code-514", "label-453")
        item.status = ProfilePlanStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ProfilePlanStatus.CREATED)


class MemoryProfilePlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_profile_plan_store()
        item = new_profile_plan("code-514", "label-453")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ProfilePlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_profile_plan_engine()
        item = new_profile_plan("code-514", "label-453")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
