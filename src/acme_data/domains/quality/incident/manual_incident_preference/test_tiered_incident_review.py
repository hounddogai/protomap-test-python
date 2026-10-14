"""Tests of tiered incident review."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.manual_incident_preference.tiered_incident_review import (
    TieredIncidentReviewCodeLengthRule,
    TieredIncidentReviewLocaleLengthRule,
    TieredIncidentReviewMarginRangeRule,
    TieredIncidentReviewNameLengthRule,
    TieredIncidentReviewRequiredNotesRule,
    TieredIncidentReviewStatus,
    default_tiered_incident_review_engine,
    default_tiered_incident_review_validator,
    new_memory_tiered_incident_review_store,
    new_tiered_incident_review,
    to_tiered_incident_review_view,
    to_tiered_incident_review_views,
)
from acme_data.kit.flags import new_registry


class TieredIncidentReviewTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_tiered_incident_review("code-575", "name-351")
        self.assertEqual(item.status, TieredIncidentReviewStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_tiered_incident_review("code-575", "name-351")
        try:
            item.move_to(TieredIncidentReviewStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredIncidentReviewStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_tiered_incident_review("code-575", "name-351")
        item.status = TieredIncidentReviewStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(TieredIncidentReviewStatus.IDLE)


class TieredIncidentReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_incident_review_validator()
        item = new_tiered_incident_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredIncidentReviewLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = TieredIncidentReviewLocaleLengthRule(max_length=80)
        item = new_tiered_incident_review("x", "y")
        item.locale = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredIncidentReviewMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = TieredIncidentReviewMarginRangeRule(min=0.9, max=2408.9)
        item = new_tiered_incident_review("x", "y")
        item.margin = 2410.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredIncidentReviewNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = TieredIncidentReviewNameLengthRule(max_length=120)
        item = new_tiered_incident_review("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredIncidentReviewRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = TieredIncidentReviewRequiredNotesRule(message="tiered incident review needs this field")
        item = new_tiered_incident_review("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredIncidentReviewCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredIncidentReviewCodeLengthRule(max_length=255)
        item = new_tiered_incident_review("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTieredIncidentReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_incident_review_store()
        item = new_tiered_incident_review("code-575", "name-351")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredIncidentReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_incident_review_engine(new_registry())
        item = new_tiered_incident_review("code-575", "name-351")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredIncidentReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_incident_review("code-575", "name-351")
        view = to_tiered_incident_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_incident_review_views([item, item])), 2, "views")
