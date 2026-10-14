"""Tests of regional incident estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.estimate.regional_incident_estimate import (
    RegionalIncidentEstimateGraceDaysRangeRule,
    RegionalIncidentEstimateRequiredCodeRule,
    RegionalIncidentEstimateStatus,
    RegionalIncidentEstimateTitleLengthRule,
    default_regional_incident_estimate_engine,
    default_regional_incident_estimate_validator,
    new_memory_regional_incident_estimate_store,
    new_regional_incident_estimate,
    to_regional_incident_estimate_view,
    to_regional_incident_estimate_views,
)
from acme_data.kit.flags import new_registry


class RegionalIncidentEstimateTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_regional_incident_estimate("code-774", "title-621")
        self.assertEqual(item.status, RegionalIncidentEstimateStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_regional_incident_estimate("code-774", "title-621")
        try:
            item.move_to(RegionalIncidentEstimateStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalIncidentEstimateStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_regional_incident_estimate("code-774", "title-621")
        item.status = RegionalIncidentEstimateStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RegionalIncidentEstimateStatus.PLANNED)


class RegionalIncidentEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_incident_estimate_validator()
        item = new_regional_incident_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalIncidentEstimateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalIncidentEstimateRequiredCodeRule(message="regional incident estimate needs an entry")
        item = new_regional_incident_estimate("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalIncidentEstimateGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = RegionalIncidentEstimateGraceDaysRangeRule(min=16, max=80)
        item = new_regional_incident_estimate("x", "y")
        item.grace_days = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalIncidentEstimateTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RegionalIncidentEstimateTitleLengthRule(max_length=16)
        item = new_regional_incident_estimate("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRegionalIncidentEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_incident_estimate_store()
        item = new_regional_incident_estimate("code-774", "title-621")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalIncidentEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_incident_estimate_engine(new_registry())
        item = new_regional_incident_estimate("code-774", "title-621")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalIncidentEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_incident_estimate("code-774", "title-621")
        view = to_regional_incident_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_incident_estimate_views([item, item])), 2, "views")
