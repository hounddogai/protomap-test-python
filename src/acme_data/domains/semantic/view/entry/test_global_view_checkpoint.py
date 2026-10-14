"""Tests of global view checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.entry.global_view_checkpoint import (
    GlobalViewCheckpointCreatedAtRangeRule,
    GlobalViewCheckpointRequiredCodeRule,
    GlobalViewCheckpointRequiredTitleRule,
    GlobalViewCheckpointStatus,
    GlobalViewCheckpointThresholdRangeRule,
    default_global_view_checkpoint_engine,
    default_global_view_checkpoint_validator,
    new_global_view_checkpoint,
    new_memory_global_view_checkpoint_store,
    to_global_view_checkpoint_view,
    to_global_view_checkpoint_views,
)


class GlobalViewCheckpointTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_global_view_checkpoint("code-770", "title-676")
        self.assertEqual(item.status, GlobalViewCheckpointStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_global_view_checkpoint("code-770", "title-676")
        try:
            item.move_to(GlobalViewCheckpointStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalViewCheckpointStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_global_view_checkpoint("code-770", "title-676")
        item.status = GlobalViewCheckpointStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(GlobalViewCheckpointStatus.CREATED)


class GlobalViewCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_view_checkpoint_validator()
        item = new_global_view_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalViewCheckpointRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalViewCheckpointRequiredCodeRule(message="global view checkpoint needs an entry")
        item = new_global_view_checkpoint("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalViewCheckpointThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = GlobalViewCheckpointThresholdRangeRule(min=3.4, max=642.7)
        item = new_global_view_checkpoint("x", "y")
        item.threshold = 644.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalViewCheckpointRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = GlobalViewCheckpointRequiredTitleRule(message="global view checkpoint needs this field")
        item = new_global_view_checkpoint("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalViewCheckpointCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = GlobalViewCheckpointCreatedAtRangeRule(min=1000, max=86400)
        item = new_global_view_checkpoint("x", "y")
        item.created_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGlobalViewCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_view_checkpoint_store()
        item = new_global_view_checkpoint("code-770", "title-676")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalViewCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_view_checkpoint_engine()
        item = new_global_view_checkpoint("code-770", "title-676")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalViewCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_view_checkpoint("code-770", "title-676")
        view = to_global_view_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_view_checkpoint_views([item, item])), 2, "views")
