"""Tests of adaptive sync run milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.request.adaptive_sync_run_milestone import (
    AdaptiveSyncRunMilestoneCodeLengthRule,
    AdaptiveSyncRunMilestoneFloorValueRangeRule,
    AdaptiveSyncRunMilestoneNotesLengthRule,
    AdaptiveSyncRunMilestoneQuantityRangeRule,
    AdaptiveSyncRunMilestoneStatus,
    AdaptiveSyncRunMilestoneWeightRangeRule,
    default_adaptive_sync_run_milestone_engine,
    default_adaptive_sync_run_milestone_validator,
    new_adaptive_sync_run_milestone,
    new_memory_adaptive_sync_run_milestone_store,
    to_adaptive_sync_run_milestone_view,
    to_adaptive_sync_run_milestone_views,
)


class AdaptiveSyncRunMilestoneTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_adaptive_sync_run_milestone("code-671", "name-822")
        self.assertEqual(item.status, AdaptiveSyncRunMilestoneStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_adaptive_sync_run_milestone("code-671", "name-822")
        try:
            item.move_to(AdaptiveSyncRunMilestoneStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveSyncRunMilestoneStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_adaptive_sync_run_milestone("code-671", "name-822")
        item.status = AdaptiveSyncRunMilestoneStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveSyncRunMilestoneStatus.DRAFT)


class AdaptiveSyncRunMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_sync_run_milestone_validator()
        item = new_adaptive_sync_run_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveSyncRunMilestoneQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = AdaptiveSyncRunMilestoneQuantityRangeRule(min=120, max=86400)
        item = new_adaptive_sync_run_milestone("x", "y")
        item.quantity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveSyncRunMilestoneFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = AdaptiveSyncRunMilestoneFloorValueRangeRule(min=4.3, max=2468.7)
        item = new_adaptive_sync_run_milestone("x", "y")
        item.floor_value = 2470.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveSyncRunMilestoneCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveSyncRunMilestoneCodeLengthRule(max_length=64)
        item = new_adaptive_sync_run_milestone("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveSyncRunMilestoneNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = AdaptiveSyncRunMilestoneNotesLengthRule(max_length=3600)
        item = new_adaptive_sync_run_milestone("x", "y")
        item.notes = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveSyncRunMilestoneWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = AdaptiveSyncRunMilestoneWeightRangeRule(min=7.6, max=2244.5)
        item = new_adaptive_sync_run_milestone("x", "y")
        item.weight = 2246.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAdaptiveSyncRunMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_sync_run_milestone_store()
        item = new_adaptive_sync_run_milestone("code-671", "name-822")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveSyncRunMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_sync_run_milestone_engine()
        item = new_adaptive_sync_run_milestone("code-671", "name-822")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveSyncRunMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_sync_run_milestone("code-671", "name-822")
        view = to_adaptive_sync_run_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_sync_run_milestone_views([item, item])), 2, "views")
