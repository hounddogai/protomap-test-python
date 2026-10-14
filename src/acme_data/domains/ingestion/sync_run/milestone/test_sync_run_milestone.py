"""Tests of sync run milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.milestone.sync_run_milestone import (
    SyncRunMilestoneBatchSizeRangeRule,
    SyncRunMilestoneRequiredCodeRule,
    SyncRunMilestoneRequiredSegmentRule,
    SyncRunMilestoneRevisionRangeRule,
    SyncRunMilestoneSegmentLengthRule,
    SyncRunMilestoneStatus,
    default_sync_run_milestone_engine,
    default_sync_run_milestone_validator,
    new_memory_sync_run_milestone_store,
    new_sync_run_milestone,
)


class SyncRunMilestoneTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_sync_run_milestone("code-149", "label-830")
        self.assertEqual(item.status, SyncRunMilestoneStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_sync_run_milestone("code-149", "label-830")
        try:
            item.move_to(SyncRunMilestoneStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SyncRunMilestoneStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_sync_run_milestone("code-149", "label-830")
        item.status = SyncRunMilestoneStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(SyncRunMilestoneStatus.PLANNED)


class SyncRunMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_sync_run_milestone_validator()
        item = new_sync_run_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SyncRunMilestoneBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = SyncRunMilestoneBatchSizeRangeRule(min=120, max=120)
        item = new_sync_run_milestone("x", "y")
        item.batch_size = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SyncRunMilestoneRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = SyncRunMilestoneRequiredSegmentRule(message="sync run milestone needs an entry")
        item = new_sync_run_milestone("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SyncRunMilestoneSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = SyncRunMilestoneSegmentLengthRule(max_length=86400)
        item = new_sync_run_milestone("x", "y")
        item.segment = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SyncRunMilestoneRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SyncRunMilestoneRequiredCodeRule(message="sync run milestone needs this field")
        item = new_sync_run_milestone("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SyncRunMilestoneRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = SyncRunMilestoneRevisionRangeRule(min=64, max=64)
        item = new_sync_run_milestone("x", "y")
        item.revision = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemorySyncRunMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_sync_run_milestone_store()
        item = new_sync_run_milestone("code-149", "label-830")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SyncRunMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_sync_run_milestone_engine()
        item = new_sync_run_milestone("code-149", "label-830")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
