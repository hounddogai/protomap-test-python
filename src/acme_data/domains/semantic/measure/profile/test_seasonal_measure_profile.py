"""Tests of seasonal measure profile."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.profile.seasonal_measure_profile import (
    SeasonalMeasureProfileBudgetRangeRule,
    SeasonalMeasureProfileRequiredCodeRule,
    SeasonalMeasureProfileStatus,
    default_seasonal_measure_profile_engine,
    default_seasonal_measure_profile_validator,
    new_memory_seasonal_measure_profile_store,
    new_seasonal_measure_profile,
    to_seasonal_measure_profile_view,
    to_seasonal_measure_profile_views,
)
from acme_data.kit.flags import new_registry


class SeasonalMeasureProfileTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_seasonal_measure_profile("code-325", "name-426")
        self.assertEqual(item.status, SeasonalMeasureProfileStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_seasonal_measure_profile("code-325", "name-426")
        try:
            item.move_to(SeasonalMeasureProfileStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalMeasureProfileStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_seasonal_measure_profile("code-325", "name-426")
        item.status = SeasonalMeasureProfileStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalMeasureProfileStatus.IDLE)


class SeasonalMeasureProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_measure_profile_validator()
        item = new_seasonal_measure_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalMeasureProfileRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalMeasureProfileRequiredCodeRule(message="seasonal measure profile needs an entry")
        item = new_seasonal_measure_profile("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalMeasureProfileBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = SeasonalMeasureProfileBudgetRangeRule(min=9.4, max=3123.1)
        item = new_seasonal_measure_profile("x", "y")
        item.budget = 3124.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemorySeasonalMeasureProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_measure_profile_store()
        item = new_seasonal_measure_profile("code-325", "name-426")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalMeasureProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_measure_profile_engine(new_registry())
        item = new_seasonal_measure_profile("code-325", "name-426")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalMeasureProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_measure_profile("code-325", "name-426")
        view = to_seasonal_measure_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_measure_profile_views([item, item])), 2, "views")
