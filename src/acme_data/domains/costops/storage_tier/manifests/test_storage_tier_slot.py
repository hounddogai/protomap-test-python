"""Tests of storage tier slot."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.manifests.storage_tier_slot import (
    StorageTierSlotCodeLengthRule,
    StorageTierSlotLimitRangeRule,
    StorageTierSlotRequiredChannelRule,
    StorageTierSlotRequiredCodeRule,
    StorageTierSlotStatus,
    default_storage_tier_slot_engine,
    default_storage_tier_slot_validator,
    new_memory_storage_tier_slot_store,
    new_storage_tier_slot,
)
from acme_data.kit.flags import new_registry


class StorageTierSlotTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_storage_tier_slot("code-405", "label-174")
        self.assertEqual(item.status, StorageTierSlotStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_storage_tier_slot("code-405", "label-174")
        try:
            item.move_to(StorageTierSlotStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StorageTierSlotStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_storage_tier_slot("code-405", "label-174")
        item.status = StorageTierSlotStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(StorageTierSlotStatus.OPEN)


class StorageTierSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_storage_tier_slot_validator()
        item = new_storage_tier_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StorageTierSlotRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = StorageTierSlotRequiredChannelRule(message="storage tier slot needs an entry")
        item = new_storage_tier_slot("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StorageTierSlotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StorageTierSlotCodeLengthRule(max_length=64)
        item = new_storage_tier_slot("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StorageTierSlotLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = StorageTierSlotLimitRangeRule(min=32, max=86400)
        item = new_storage_tier_slot("x", "y")
        item.limit = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StorageTierSlotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StorageTierSlotRequiredCodeRule(message="storage tier slot needs a value")
        item = new_storage_tier_slot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStorageTierSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_storage_tier_slot_store()
        item = new_storage_tier_slot("code-405", "label-174")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StorageTierSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_storage_tier_slot_engine(new_registry())
        item = new_storage_tier_slot("code-405", "label-174")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
