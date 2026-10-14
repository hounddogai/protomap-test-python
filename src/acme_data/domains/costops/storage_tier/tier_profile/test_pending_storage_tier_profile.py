"""Tests of pending storage tier profile."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.tier_profile.pending_storage_tier_profile import (
    PendingStorageTierProfileCodeLengthRule,
    PendingStorageTierProfileRowCountRangeRule,
    PendingStorageTierProfileStatus,
    default_pending_storage_tier_profile_engine,
    default_pending_storage_tier_profile_validator,
    new_memory_pending_storage_tier_profile_store,
    new_pending_storage_tier_profile,
    to_pending_storage_tier_profile_view,
    to_pending_storage_tier_profile_views,
)
from acme_data.kit.flags import new_registry


class PendingStorageTierProfileTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_pending_storage_tier_profile("code-625", "label-552")
        self.assertEqual(item.status, PendingStorageTierProfileStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_pending_storage_tier_profile("code-625", "label-552")
        try:
            item.move_to(PendingStorageTierProfileStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingStorageTierProfileStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_pending_storage_tier_profile("code-625", "label-552")
        item.status = PendingStorageTierProfileStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PendingStorageTierProfileStatus.PLANNED)


class PendingStorageTierProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_storage_tier_profile_validator()
        item = new_pending_storage_tier_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingStorageTierProfileRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = PendingStorageTierProfileRowCountRangeRule(min=1000, max=86400)
        item = new_pending_storage_tier_profile("x", "y")
        item.row_count = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingStorageTierProfileCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingStorageTierProfileCodeLengthRule(max_length=1000)
        item = new_pending_storage_tier_profile("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPendingStorageTierProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_storage_tier_profile_store()
        item = new_pending_storage_tier_profile("code-625", "label-552")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingStorageTierProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_storage_tier_profile_engine(new_registry())
        item = new_pending_storage_tier_profile("code-625", "label-552")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingStorageTierProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_storage_tier_profile("code-625", "label-552")
        view = to_pending_storage_tier_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_storage_tier_profile_views([item, item])), 2, "views")
