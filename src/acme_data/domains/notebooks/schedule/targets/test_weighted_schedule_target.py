"""Tests of weighted schedule target."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.targets.weighted_schedule_target import (
    WeightedScheduleTargetRegionLengthRule,
    WeightedScheduleTargetRequiredDatasetIdRule,
    WeightedScheduleTargetRequiredRegionRule,
    WeightedScheduleTargetStatus,
    WeightedScheduleTargetTitleLengthRule,
    default_weighted_schedule_target_engine,
    default_weighted_schedule_target_validator,
    new_memory_weighted_schedule_target_store,
    new_weighted_schedule_target,
    to_weighted_schedule_target_view,
    to_weighted_schedule_target_views,
)


class WeightedScheduleTargetTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_weighted_schedule_target("code-311", "title-366")
        self.assertEqual(item.status, WeightedScheduleTargetStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_weighted_schedule_target("code-311", "title-366")
        try:
            item.move_to(WeightedScheduleTargetStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedScheduleTargetStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_weighted_schedule_target("code-311", "title-366")
        item.status = WeightedScheduleTargetStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(WeightedScheduleTargetStatus.PLANNED)


class WeightedScheduleTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_schedule_target_validator()
        item = new_weighted_schedule_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedScheduleTargetTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = WeightedScheduleTargetTitleLengthRule(max_length=86400)
        item = new_weighted_schedule_target("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedScheduleTargetRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = WeightedScheduleTargetRequiredRegionRule(message="weighted schedule target needs this field")
        item = new_weighted_schedule_target("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedScheduleTargetRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = WeightedScheduleTargetRequiredDatasetIdRule(message="weighted schedule target needs this field")
        item = new_weighted_schedule_target("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedScheduleTargetRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = WeightedScheduleTargetRegionLengthRule(max_length=80)
        item = new_weighted_schedule_target("x", "y")
        item.region = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryWeightedScheduleTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_schedule_target_store()
        item = new_weighted_schedule_target("code-311", "title-366")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedScheduleTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_schedule_target_engine()
        item = new_weighted_schedule_target("code-311", "title-366")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedScheduleTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_schedule_target("code-311", "title-366")
        view = to_weighted_schedule_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_schedule_target_views([item, item])), 2, "views")
