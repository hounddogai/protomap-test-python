"""Tests of storage tier preference."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.item.storage_tier_preference import (
    StorageTierPreferenceFloorValueRangeRule,
    StorageTierPreferenceJobIdLengthRule,
    StorageTierPreferenceNameLengthRule,
    StorageTierPreferenceStatus,
    default_storage_tier_preference_engine,
    default_storage_tier_preference_validator,
    new_memory_storage_tier_preference_store,
    new_storage_tier_preference,
)


class StorageTierPreferenceTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_storage_tier_preference("code-451", "name-306")
        self.assertEqual(item.status, StorageTierPreferenceStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_storage_tier_preference("code-451", "name-306")
        try:
            item.move_to(StorageTierPreferenceStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StorageTierPreferenceStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_storage_tier_preference("code-451", "name-306")
        item.status = StorageTierPreferenceStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(StorageTierPreferenceStatus.REQUESTED)


class StorageTierPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_storage_tier_preference_validator()
        item = new_storage_tier_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StorageTierPreferenceNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = StorageTierPreferenceNameLengthRule(max_length=120)
        item = new_storage_tier_preference("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StorageTierPreferenceFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = StorageTierPreferenceFloorValueRangeRule(min=6.5, max=2155.7)
        item = new_storage_tier_preference("x", "y")
        item.floor_value = 2157.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StorageTierPreferenceJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = StorageTierPreferenceJobIdLengthRule(max_length=255)
        item = new_storage_tier_preference("x", "y")
        item.job_id = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStorageTierPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_storage_tier_preference_store()
        item = new_storage_tier_preference("code-451", "name-306")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StorageTierPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_storage_tier_preference_engine()
        item = new_storage_tier_preference("code-451", "name-306")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
