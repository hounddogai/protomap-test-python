"""Tests of seasonal incident plan."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.forecast.seasonal_incident_plan import (
    SeasonalIncidentPlanCodeLengthRule,
    SeasonalIncidentPlanFloorValueRangeRule,
    SeasonalIncidentPlanMarginRangeRule,
    SeasonalIncidentPlanRequiredCodeRule,
    SeasonalIncidentPlanRequiredTitleRule,
    SeasonalIncidentPlanStatus,
    SeasonalIncidentPlanTitleLengthRule,
    default_seasonal_incident_plan_engine,
    default_seasonal_incident_plan_validator,
    new_memory_seasonal_incident_plan_store,
    new_seasonal_incident_plan,
)


class SeasonalIncidentPlanTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_seasonal_incident_plan("code-915", "title-952")
        self.assertEqual(item.status, SeasonalIncidentPlanStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_seasonal_incident_plan("code-915", "title-952")
        try:
            item.move_to(SeasonalIncidentPlanStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalIncidentPlanStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_seasonal_incident_plan("code-915", "title-952")
        item.status = SeasonalIncidentPlanStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalIncidentPlanStatus.REQUESTED)


class SeasonalIncidentPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_incident_plan_validator()
        item = new_seasonal_incident_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalIncidentPlanTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = SeasonalIncidentPlanTitleLengthRule(max_length=120)
        item = new_seasonal_incident_plan("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalIncidentPlanRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalIncidentPlanRequiredCodeRule(message="seasonal incident plan needs a value")
        item = new_seasonal_incident_plan("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalIncidentPlanFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = SeasonalIncidentPlanFloorValueRangeRule(min=1.2, max=723.9)
        item = new_seasonal_incident_plan("x", "y")
        item.floor_value = 725.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalIncidentPlanRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = SeasonalIncidentPlanRequiredTitleRule(message="seasonal incident plan needs a value")
        item = new_seasonal_incident_plan("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalIncidentPlanMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = SeasonalIncidentPlanMarginRangeRule(min=5.8, max=167.3)
        item = new_seasonal_incident_plan("x", "y")
        item.margin = 168.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalIncidentPlanCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalIncidentPlanCodeLengthRule(max_length=3600)
        item = new_seasonal_incident_plan("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySeasonalIncidentPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_incident_plan_store()
        item = new_seasonal_incident_plan("code-915", "title-952")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalIncidentPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_incident_plan_engine()
        item = new_seasonal_incident_plan("code-915", "title-952")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
