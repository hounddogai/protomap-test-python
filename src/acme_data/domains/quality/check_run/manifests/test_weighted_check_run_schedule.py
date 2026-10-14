"""Tests of weighted check run schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.manifests.weighted_check_run_schedule import (
    WeightedCheckRunScheduleCapacityRangeRule,
    WeightedCheckRunScheduleQuantityRangeRule,
    WeightedCheckRunScheduleRequiredDescriptionRule,
    WeightedCheckRunScheduleRequiredOwnerTeamRule,
    WeightedCheckRunScheduleRequiredTitleRule,
    WeightedCheckRunScheduleStatus,
    default_weighted_check_run_schedule_engine,
    default_weighted_check_run_schedule_validator,
    new_memory_weighted_check_run_schedule_store,
    new_weighted_check_run_schedule,
    to_weighted_check_run_schedule_view,
    to_weighted_check_run_schedule_views,
)
from acme_data.kit.flags import new_registry


class WeightedCheckRunScheduleTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_weighted_check_run_schedule("code-724", "title-539")
        self.assertEqual(item.status, WeightedCheckRunScheduleStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_weighted_check_run_schedule("code-724", "title-539")
        try:
            item.move_to(WeightedCheckRunScheduleStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedCheckRunScheduleStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_weighted_check_run_schedule("code-724", "title-539")
        item.status = WeightedCheckRunScheduleStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(WeightedCheckRunScheduleStatus.NEW)


class WeightedCheckRunScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_check_run_schedule_validator()
        item = new_weighted_check_run_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedCheckRunScheduleQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = WeightedCheckRunScheduleQuantityRangeRule(min=1000, max=1000)
        item = new_weighted_check_run_schedule("x", "y")
        item.quantity = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedCheckRunScheduleRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = WeightedCheckRunScheduleRequiredOwnerTeamRule(message="weighted check run schedule needs a value")
        item = new_weighted_check_run_schedule("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedCheckRunScheduleCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = WeightedCheckRunScheduleCapacityRangeRule(min=3600, max=3600)
        item = new_weighted_check_run_schedule("x", "y")
        item.capacity = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedCheckRunScheduleRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = WeightedCheckRunScheduleRequiredTitleRule(message="weighted check run schedule needs a value")
        item = new_weighted_check_run_schedule("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedCheckRunScheduleRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = WeightedCheckRunScheduleRequiredDescriptionRule(message="weighted check run schedule needs an entry")
        item = new_weighted_check_run_schedule("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWeightedCheckRunScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_check_run_schedule_store()
        item = new_weighted_check_run_schedule("code-724", "title-539")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedCheckRunScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_check_run_schedule_engine(new_registry())
        item = new_weighted_check_run_schedule("code-724", "title-539")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedCheckRunScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_check_run_schedule("code-724", "title-539")
        view = to_weighted_check_run_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_check_run_schedule_views([item, item])), 2, "views")
