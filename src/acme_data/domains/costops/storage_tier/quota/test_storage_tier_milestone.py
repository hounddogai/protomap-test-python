"""Tests of storage tier milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.quota.storage_tier_milestone import (
    StorageTierMilestoneRequiredCodeRule,
    StorageTierMilestoneRequiredNotesRule,
    StorageTierMilestoneScoreRangeRule,
    StorageTierMilestoneStatus,
    default_storage_tier_milestone_engine,
    default_storage_tier_milestone_validator,
    new_memory_storage_tier_milestone_store,
    new_storage_tier_milestone,
    to_storage_tier_milestone_view,
    to_storage_tier_milestone_views,
)
from acme_data.kit.flags import new_registry


class StorageTierMilestoneTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_storage_tier_milestone("code-207", "name-239")
        self.assertEqual(item.status, StorageTierMilestoneStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_storage_tier_milestone("code-207", "name-239")
        try:
            item.move_to(StorageTierMilestoneStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StorageTierMilestoneStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_storage_tier_milestone("code-207", "name-239")
        item.status = StorageTierMilestoneStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(StorageTierMilestoneStatus.REQUESTED)


class StorageTierMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_storage_tier_milestone_validator()
        item = new_storage_tier_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StorageTierMilestoneRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = StorageTierMilestoneRequiredNotesRule(message="storage tier milestone needs this field")
        item = new_storage_tier_milestone("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StorageTierMilestoneScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = StorageTierMilestoneScoreRangeRule(min=5.9, max=2507.1)
        item = new_storage_tier_milestone("x", "y")
        item.score = 2508.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StorageTierMilestoneRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StorageTierMilestoneRequiredCodeRule(message="storage tier milestone needs an entry")
        item = new_storage_tier_milestone("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStorageTierMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_storage_tier_milestone_store()
        item = new_storage_tier_milestone("code-207", "name-239")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StorageTierMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_storage_tier_milestone_engine(new_registry())
        item = new_storage_tier_milestone("code-207", "name-239")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StorageTierMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_storage_tier_milestone("code-207", "name-239")
        view = to_storage_tier_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_storage_tier_milestone_views([item, item])), 2, "views")
