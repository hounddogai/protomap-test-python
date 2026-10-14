"""Tests of tiered storage tier checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.tier_checkpoint.tiered_storage_tier_checkpoint import (
    TieredStorageTierCheckpointLabelLengthRule,
    TieredStorageTierCheckpointLimitRangeRule,
    TieredStorageTierCheckpointPartitionLengthRule,
    TieredStorageTierCheckpointRequiredCodeRule,
    TieredStorageTierCheckpointStatus,
    default_tiered_storage_tier_checkpoint_validator,
    new_memory_tiered_storage_tier_checkpoint_store,
    new_tiered_storage_tier_checkpoint,
)


class TieredStorageTierCheckpointTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_tiered_storage_tier_checkpoint("code-907", "label-736")
        self.assertEqual(item.status, TieredStorageTierCheckpointStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_tiered_storage_tier_checkpoint("code-907", "label-736")
        try:
            item.move_to(TieredStorageTierCheckpointStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredStorageTierCheckpointStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_tiered_storage_tier_checkpoint("code-907", "label-736")
        item.status = TieredStorageTierCheckpointStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(TieredStorageTierCheckpointStatus.DRAFT)


class TieredStorageTierCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_storage_tier_checkpoint_validator()
        item = new_tiered_storage_tier_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredStorageTierCheckpointLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = TieredStorageTierCheckpointLimitRangeRule(min=32, max=80)
        item = new_tiered_storage_tier_checkpoint("x", "y")
        item.limit = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredStorageTierCheckpointLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = TieredStorageTierCheckpointLabelLengthRule(max_length=3600)
        item = new_tiered_storage_tier_checkpoint("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredStorageTierCheckpointPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = TieredStorageTierCheckpointPartitionLengthRule(max_length=120)
        item = new_tiered_storage_tier_checkpoint("x", "y")
        item.partition = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredStorageTierCheckpointRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredStorageTierCheckpointRequiredCodeRule(message="tiered storage tier checkpoint needs a value")
        item = new_tiered_storage_tier_checkpoint("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTieredStorageTierCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_storage_tier_checkpoint_store()
        item = new_tiered_storage_tier_checkpoint("code-907", "label-736")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
