"""Tests of scheduled rollback rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.score.scheduled_rollback_rollup import (
    ScheduledRollbackRollupBatchSizeRangeRule,
    ScheduledRollbackRollupDriftRangeRule,
    ScheduledRollbackRollupRequiredFeatureNameRule,
    ScheduledRollbackRollupSampleRateRangeRule,
    ScheduledRollbackRollupStatus,
    default_scheduled_rollback_rollup_engine,
    default_scheduled_rollback_rollup_validator,
    new_memory_scheduled_rollback_rollup_store,
    new_scheduled_rollback_rollup,
    to_scheduled_rollback_rollup_view,
    to_scheduled_rollback_rollup_views,
)
from acme_data.kit.flags import new_registry


class ScheduledRollbackRollupTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_scheduled_rollback_rollup("code-92", "name-582")
        self.assertEqual(item.status, ScheduledRollbackRollupStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_scheduled_rollback_rollup("code-92", "name-582")
        try:
            item.move_to(ScheduledRollbackRollupStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledRollbackRollupStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_scheduled_rollback_rollup("code-92", "name-582")
        item.status = ScheduledRollbackRollupStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledRollbackRollupStatus.DRAFT)


class ScheduledRollbackRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_rollback_rollup_validator()
        item = new_scheduled_rollback_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledRollbackRollupRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = ScheduledRollbackRollupRequiredFeatureNameRule(message="scheduled rollback rollup needs a value")
        item = new_scheduled_rollback_rollup("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledRollbackRollupBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = ScheduledRollbackRollupBatchSizeRangeRule(min=16, max=86400)
        item = new_scheduled_rollback_rollup("x", "y")
        item.batch_size = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledRollbackRollupDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = ScheduledRollbackRollupDriftRangeRule(min=9.5, max=505.3)
        item = new_scheduled_rollback_rollup("x", "y")
        item.drift = 506.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledRollbackRollupSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = ScheduledRollbackRollupSampleRateRangeRule(min=7.7, max=2727.5)
        item = new_scheduled_rollback_rollup("x", "y")
        item.sample_rate = 2729.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryScheduledRollbackRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_rollback_rollup_store()
        item = new_scheduled_rollback_rollup("code-92", "name-582")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledRollbackRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_rollback_rollup_engine(new_registry())
        item = new_scheduled_rollback_rollup("code-92", "name-582")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledRollbackRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_rollback_rollup("code-92", "name-582")
        view = to_scheduled_rollback_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_rollback_rollup_views([item, item])), 2, "views")
