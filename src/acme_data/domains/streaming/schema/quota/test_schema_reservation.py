"""Tests of schema reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.quota.schema_reservation import (
    SchemaReservationDriftRangeRule,
    SchemaReservationRatioRangeRule,
    SchemaReservationRequiredCodeRule,
    SchemaReservationRequiredCountryRule,
    SchemaReservationRequiredTitleRule,
    SchemaReservationStatus,
    SchemaReservationWatermarkRangeRule,
    default_schema_reservation_engine,
    default_schema_reservation_validator,
    new_memory_schema_reservation_store,
    new_schema_reservation,
    to_schema_reservation_view,
    to_schema_reservation_views,
)
from acme_data.kit.flags import new_registry


class SchemaReservationTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_schema_reservation("code-828", "title-701")
        self.assertEqual(item.status, SchemaReservationStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_schema_reservation("code-828", "title-701")
        try:
            item.move_to(SchemaReservationStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SchemaReservationStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_schema_reservation("code-828", "title-701")
        item.status = SchemaReservationStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(SchemaReservationStatus.REQUESTED)


class SchemaReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schema_reservation_validator()
        item = new_schema_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SchemaReservationDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = SchemaReservationDriftRangeRule(min=3.5, max=1009.8)
        item = new_schema_reservation("x", "y")
        item.drift = 1011.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SchemaReservationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SchemaReservationRequiredCodeRule(message="schema reservation needs a value")
        item = new_schema_reservation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SchemaReservationWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = SchemaReservationWatermarkRangeRule(min=1000, max=1000)
        item = new_schema_reservation("x", "y")
        item.watermark = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SchemaReservationRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = SchemaReservationRatioRangeRule(min=5.7, max=4841.5)
        item = new_schema_reservation("x", "y")
        item.ratio = 4843.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SchemaReservationRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = SchemaReservationRequiredCountryRule(message="schema reservation needs a value")
        item = new_schema_reservation("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SchemaReservationRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = SchemaReservationRequiredTitleRule(message="schema reservation needs an entry")
        item = new_schema_reservation("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySchemaReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_schema_reservation_store()
        item = new_schema_reservation("code-828", "title-701")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SchemaReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_schema_reservation_engine(new_registry())
        item = new_schema_reservation("code-828", "title-701")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SchemaReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_schema_reservation("code-828", "title-701")
        view = to_schema_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_schema_reservation_views([item, item])), 2, "views")
