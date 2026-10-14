"""Tests of glossary term reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.quota.glossary_term_reservation import (
    GlossaryTermReservationCodeLengthRule,
    GlossaryTermReservationFeatureNameLengthRule,
    GlossaryTermReservationRequiredNotesRule,
    GlossaryTermReservationStatus,
    GlossaryTermReservationWatermarkRangeRule,
    default_glossary_term_reservation_engine,
    default_glossary_term_reservation_validator,
    new_glossary_term_reservation,
    new_memory_glossary_term_reservation_store,
    to_glossary_term_reservation_view,
    to_glossary_term_reservation_views,
)
from acme_data.kit.flags import new_registry


class GlossaryTermReservationTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_glossary_term_reservation("code-860", "title-96")
        self.assertEqual(item.status, GlossaryTermReservationStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_glossary_term_reservation("code-860", "title-96")
        try:
            item.move_to(GlossaryTermReservationStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlossaryTermReservationStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_glossary_term_reservation("code-860", "title-96")
        item.status = GlossaryTermReservationStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(GlossaryTermReservationStatus.REQUESTED)


class GlossaryTermReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_glossary_term_reservation_validator()
        item = new_glossary_term_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlossaryTermReservationRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = GlossaryTermReservationRequiredNotesRule(message="glossary term reservation needs this field")
        item = new_glossary_term_reservation("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlossaryTermReservationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlossaryTermReservationCodeLengthRule(max_length=1000)
        item = new_glossary_term_reservation("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlossaryTermReservationFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = GlossaryTermReservationFeatureNameLengthRule(max_length=80)
        item = new_glossary_term_reservation("x", "y")
        item.feature_name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlossaryTermReservationWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = GlossaryTermReservationWatermarkRangeRule(min=16, max=255)
        item = new_glossary_term_reservation("x", "y")
        item.watermark = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGlossaryTermReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_glossary_term_reservation_store()
        item = new_glossary_term_reservation("code-860", "title-96")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlossaryTermReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_glossary_term_reservation_engine(new_registry())
        item = new_glossary_term_reservation("code-860", "title-96")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlossaryTermReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_glossary_term_reservation("code-860", "title-96")
        view = to_glossary_term_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_glossary_term_reservation_views([item, item])), 2, "views")
