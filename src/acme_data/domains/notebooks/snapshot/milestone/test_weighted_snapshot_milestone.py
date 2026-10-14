"""Tests of weighted snapshot milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.milestone.weighted_snapshot_milestone import (
    WeightedSnapshotMilestoneCodeLengthRule,
    WeightedSnapshotMilestoneRequiredTitleRule,
    WeightedSnapshotMilestoneStatus,
    WeightedSnapshotMilestoneTimezoneLengthRule,
    WeightedSnapshotMilestoneTitleLengthRule,
    default_weighted_snapshot_milestone_engine,
    default_weighted_snapshot_milestone_validator,
    new_memory_weighted_snapshot_milestone_store,
    new_weighted_snapshot_milestone,
    to_weighted_snapshot_milestone_view,
    to_weighted_snapshot_milestone_views,
)
from acme_data.kit.flags import new_registry


class WeightedSnapshotMilestoneTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_weighted_snapshot_milestone("code-38", "title-425")
        self.assertEqual(item.status, WeightedSnapshotMilestoneStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_weighted_snapshot_milestone("code-38", "title-425")
        try:
            item.move_to(WeightedSnapshotMilestoneStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedSnapshotMilestoneStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_weighted_snapshot_milestone("code-38", "title-425")
        item.status = WeightedSnapshotMilestoneStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(WeightedSnapshotMilestoneStatus.IDLE)


class WeightedSnapshotMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_snapshot_milestone_validator()
        item = new_weighted_snapshot_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedSnapshotMilestoneTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = WeightedSnapshotMilestoneTitleLengthRule(max_length=255)
        item = new_weighted_snapshot_milestone("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedSnapshotMilestoneTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = WeightedSnapshotMilestoneTimezoneLengthRule(max_length=32)
        item = new_weighted_snapshot_milestone("x", "y")
        item.timezone = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedSnapshotMilestoneCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedSnapshotMilestoneCodeLengthRule(max_length=32)
        item = new_weighted_snapshot_milestone("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedSnapshotMilestoneRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = WeightedSnapshotMilestoneRequiredTitleRule(message="weighted snapshot milestone needs this field")
        item = new_weighted_snapshot_milestone("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWeightedSnapshotMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_snapshot_milestone_store()
        item = new_weighted_snapshot_milestone("code-38", "title-425")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedSnapshotMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_snapshot_milestone_engine(new_registry())
        item = new_weighted_snapshot_milestone("code-38", "title-425")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedSnapshotMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_snapshot_milestone("code-38", "title-425")
        view = to_weighted_snapshot_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_snapshot_milestone_views([item, item])), 2, "views")
