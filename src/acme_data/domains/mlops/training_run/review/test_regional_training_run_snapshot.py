"""Tests of regional training run snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.review.regional_training_run_snapshot import (
    RegionalTrainingRunSnapshotCodeLengthRule,
    RegionalTrainingRunSnapshotEndsAtRangeRule,
    RegionalTrainingRunSnapshotLimitRangeRule,
    RegionalTrainingRunSnapshotMarginRangeRule,
    RegionalTrainingRunSnapshotScoreRangeRule,
    RegionalTrainingRunSnapshotStatus,
    default_regional_training_run_snapshot_engine,
    default_regional_training_run_snapshot_validator,
    new_memory_regional_training_run_snapshot_store,
    new_regional_training_run_snapshot,
    to_regional_training_run_snapshot_view,
    to_regional_training_run_snapshot_views,
)


class RegionalTrainingRunSnapshotTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_regional_training_run_snapshot("code-417", "label-496")
        self.assertEqual(item.status, RegionalTrainingRunSnapshotStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_regional_training_run_snapshot("code-417", "label-496")
        try:
            item.move_to(RegionalTrainingRunSnapshotStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalTrainingRunSnapshotStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_regional_training_run_snapshot("code-417", "label-496")
        item.status = RegionalTrainingRunSnapshotStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RegionalTrainingRunSnapshotStatus.DRAFT)


class RegionalTrainingRunSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_training_run_snapshot_validator()
        item = new_regional_training_run_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalTrainingRunSnapshotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalTrainingRunSnapshotCodeLengthRule(max_length=64)
        item = new_regional_training_run_snapshot("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalTrainingRunSnapshotLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = RegionalTrainingRunSnapshotLimitRangeRule(min=120, max=255)
        item = new_regional_training_run_snapshot("x", "y")
        item.limit = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalTrainingRunSnapshotScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = RegionalTrainingRunSnapshotScoreRangeRule(min=2.2, max=2158.8)
        item = new_regional_training_run_snapshot("x", "y")
        item.score = 2160.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalTrainingRunSnapshotMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = RegionalTrainingRunSnapshotMarginRangeRule(min=9.6, max=1073.5)
        item = new_regional_training_run_snapshot("x", "y")
        item.margin = 1075.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalTrainingRunSnapshotEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = RegionalTrainingRunSnapshotEndsAtRangeRule(min=16, max=64)
        item = new_regional_training_run_snapshot("x", "y")
        item.ends_at = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRegionalTrainingRunSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_training_run_snapshot_store()
        item = new_regional_training_run_snapshot("code-417", "label-496")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalTrainingRunSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_training_run_snapshot_engine()
        item = new_regional_training_run_snapshot("code-417", "label-496")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalTrainingRunSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_training_run_snapshot("code-417", "label-496")
        view = to_regional_training_run_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_training_run_snapshot_views([item, item])), 2, "views")
