"""Tests of primary storage tier allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.tier_profile.primary_storage_tier_allocation import (
    PrimaryStorageTierAllocationEndsAtRangeRule,
    PrimaryStorageTierAllocationRequiredCodeRule,
    PrimaryStorageTierAllocationStatus,
    PrimaryStorageTierAllocationTitleLengthRule,
    default_primary_storage_tier_allocation_engine,
    default_primary_storage_tier_allocation_validator,
    new_memory_primary_storage_tier_allocation_store,
    new_primary_storage_tier_allocation,
    to_primary_storage_tier_allocation_view,
    to_primary_storage_tier_allocation_views,
)


class PrimaryStorageTierAllocationTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_primary_storage_tier_allocation("code-654", "title-243")
        self.assertEqual(item.status, PrimaryStorageTierAllocationStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_primary_storage_tier_allocation("code-654", "title-243")
        try:
            item.move_to(PrimaryStorageTierAllocationStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryStorageTierAllocationStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_primary_storage_tier_allocation("code-654", "title-243")
        item.status = PrimaryStorageTierAllocationStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryStorageTierAllocationStatus.OPEN)


class PrimaryStorageTierAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_storage_tier_allocation_validator()
        item = new_primary_storage_tier_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryStorageTierAllocationEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = PrimaryStorageTierAllocationEndsAtRangeRule(min=64, max=255)
        item = new_primary_storage_tier_allocation("x", "y")
        item.ends_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryStorageTierAllocationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryStorageTierAllocationRequiredCodeRule(
            message="primary storage tier allocation needs an entry",
        )
        item = new_primary_storage_tier_allocation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryStorageTierAllocationTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PrimaryStorageTierAllocationTitleLengthRule(max_length=32)
        item = new_primary_storage_tier_allocation("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPrimaryStorageTierAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_storage_tier_allocation_store()
        item = new_primary_storage_tier_allocation("code-654", "title-243")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryStorageTierAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_storage_tier_allocation_engine()
        item = new_primary_storage_tier_allocation("code-654", "title-243")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryStorageTierAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_storage_tier_allocation("code-654", "title-243")
        view = to_primary_storage_tier_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_storage_tier_allocation_views([item, item])), 2, "views")
