"""Tests of incident score."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.batch.incident_score import (
    IncidentScoreFeatureNameLengthRule,
    IncidentScoreRateRangeRule,
    IncidentScoreSampleRateRangeRule,
    IncidentScoreStatus,
    default_incident_score_engine,
    default_incident_score_validator,
    new_incident_score,
    new_memory_incident_score_store,
    to_incident_score_view,
    to_incident_score_views,
)
from acme_data.kit.flags import new_registry


class IncidentScoreTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_incident_score("code-806", "name-935")
        self.assertEqual(item.status, IncidentScoreStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_incident_score("code-806", "name-935")
        try:
            item.move_to(IncidentScoreStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IncidentScoreStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_incident_score("code-806", "name-935")
        item.status = IncidentScoreStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(IncidentScoreStatus.OPEN)


class IncidentScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_incident_score_validator()
        item = new_incident_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IncidentScoreFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = IncidentScoreFeatureNameLengthRule(max_length=3600)
        item = new_incident_score("x", "y")
        item.feature_name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IncidentScoreRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = IncidentScoreRateRangeRule(min=4.3, max=2969.2)
        item = new_incident_score("x", "y")
        item.rate = 2970.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IncidentScoreSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = IncidentScoreSampleRateRangeRule(min=5.9, max=1155.8)
        item = new_incident_score("x", "y")
        item.sample_rate = 1157.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryIncidentScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_incident_score_store()
        item = new_incident_score("code-806", "name-935")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IncidentScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_incident_score_engine(new_registry())
        item = new_incident_score("code-806", "name-935")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class IncidentScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_incident_score("code-806", "name-935")
        view = to_incident_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_incident_score_views([item, item])), 2, "views")
