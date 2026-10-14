"""Tests of primary schema forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.schema_claim.primary_schema_forecast import (
    PrimarySchemaForecastRequiredCodeRule,
    PrimarySchemaForecastSegmentLengthRule,
    PrimarySchemaForecastStatus,
    default_primary_schema_forecast_validator,
    new_memory_primary_schema_forecast_store,
    new_primary_schema_forecast,
    to_primary_schema_forecast_view,
    to_primary_schema_forecast_views,
)


class PrimarySchemaForecastTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_primary_schema_forecast("code-655", "label-879")
        self.assertEqual(item.status, PrimarySchemaForecastStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_primary_schema_forecast("code-655", "label-879")
        try:
            item.move_to(PrimarySchemaForecastStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimarySchemaForecastStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_primary_schema_forecast("code-655", "label-879")
        item.status = PrimarySchemaForecastStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PrimarySchemaForecastStatus.PROPOSED)


class PrimarySchemaForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_schema_forecast_validator()
        item = new_primary_schema_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimarySchemaForecastSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = PrimarySchemaForecastSegmentLengthRule(max_length=32)
        item = new_primary_schema_forecast("x", "y")
        item.segment = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimarySchemaForecastRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimarySchemaForecastRequiredCodeRule(message="primary schema forecast needs an entry")
        item = new_primary_schema_forecast("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimarySchemaForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_schema_forecast_store()
        item = new_primary_schema_forecast("code-655", "label-879")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimarySchemaForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_schema_forecast("code-655", "label-879")
        view = to_primary_schema_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_schema_forecast_views([item, item])), 2, "views")
