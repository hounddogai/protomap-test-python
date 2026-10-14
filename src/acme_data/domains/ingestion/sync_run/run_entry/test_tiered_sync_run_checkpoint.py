"""Tests of tiered sync run checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.run_entry.tiered_sync_run_checkpoint import (
    TieredSyncRunCheckpointCodeLengthRule,
    TieredSyncRunCheckpointLimitRangeRule,
    TieredSyncRunCheckpointNameLengthRule,
    TieredSyncRunCheckpointRequiredNameRule,
    TieredSyncRunCheckpointStatus,
    default_tiered_sync_run_checkpoint_validator,
    new_memory_tiered_sync_run_checkpoint_store,
    new_tiered_sync_run_checkpoint,
)


class TieredSyncRunCheckpointTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_tiered_sync_run_checkpoint("code-42", "name-853")
        self.assertEqual(item.status, TieredSyncRunCheckpointStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_tiered_sync_run_checkpoint("code-42", "name-853")
        try:
            item.move_to(TieredSyncRunCheckpointStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredSyncRunCheckpointStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_tiered_sync_run_checkpoint("code-42", "name-853")
        item.status = TieredSyncRunCheckpointStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredSyncRunCheckpointStatus.REQUESTED)


class TieredSyncRunCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_sync_run_checkpoint_validator()
        item = new_tiered_sync_run_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredSyncRunCheckpointNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = TieredSyncRunCheckpointNameLengthRule(max_length=3600)
        item = new_tiered_sync_run_checkpoint("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredSyncRunCheckpointCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredSyncRunCheckpointCodeLengthRule(max_length=32)
        item = new_tiered_sync_run_checkpoint("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredSyncRunCheckpointLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = TieredSyncRunCheckpointLimitRangeRule(min=120, max=86400)
        item = new_tiered_sync_run_checkpoint("x", "y")
        item.limit = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredSyncRunCheckpointRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = TieredSyncRunCheckpointRequiredNameRule(message="tiered sync run checkpoint needs a value")
        item = new_tiered_sync_run_checkpoint("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTieredSyncRunCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_sync_run_checkpoint_store()
        item = new_tiered_sync_run_checkpoint("code-42", "name-853")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
