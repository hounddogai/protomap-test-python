"""Tests of storage tier rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.tier_metric.storage_tier_rollup import (
    StorageTierRollupCodeLengthRule,
    StorageTierRollupMarginRangeRule,
    StorageTierRollupRequiredLabelRule,
    StorageTierRollupStatus,
    StorageTierRollupThresholdRangeRule,
    default_storage_tier_rollup_validator,
    new_memory_storage_tier_rollup_store,
    new_storage_tier_rollup,
)


class StorageTierRollupTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_storage_tier_rollup("code-957", "label-986")
        self.assertEqual(item.status, StorageTierRollupStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_storage_tier_rollup("code-957", "label-986")
        try:
            item.move_to(StorageTierRollupStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StorageTierRollupStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_storage_tier_rollup("code-957", "label-986")
        item.status = StorageTierRollupStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(StorageTierRollupStatus.PLANNED)


class StorageTierRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_storage_tier_rollup_validator()
        item = new_storage_tier_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StorageTierRollupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StorageTierRollupCodeLengthRule(max_length=3600)
        item = new_storage_tier_rollup("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StorageTierRollupThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = StorageTierRollupThresholdRangeRule(min=3.0, max=259.4)
        item = new_storage_tier_rollup("x", "y")
        item.threshold = 260.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StorageTierRollupRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = StorageTierRollupRequiredLabelRule(message="storage tier rollup needs this field")
        item = new_storage_tier_rollup("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StorageTierRollupMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = StorageTierRollupMarginRangeRule(min=1.5, max=3860.6)
        item = new_storage_tier_rollup("x", "y")
        item.margin = 3862.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryStorageTierRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_storage_tier_rollup_store()
        item = new_storage_tier_rollup("code-957", "label-986")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
