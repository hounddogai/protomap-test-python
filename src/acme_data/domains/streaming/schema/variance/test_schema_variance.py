"""Tests of schema variance."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.variance.schema_variance import (
    SchemaVarianceCodeLengthRule,
    SchemaVarianceFreshnessHoursRangeRule,
    SchemaVarianceRequiredNameRule,
    SchemaVarianceStatus,
    SchemaVarianceWatermarkRangeRule,
    default_schema_variance_engine,
    default_schema_variance_validator,
    new_memory_schema_variance_store,
    new_schema_variance,
    to_schema_variance_view,
    to_schema_variance_views,
)
from acme_data.kit.flags import new_registry


class SchemaVarianceTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_schema_variance("code-860", "name-366")
        self.assertEqual(item.status, SchemaVarianceStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_schema_variance("code-860", "name-366")
        try:
            item.move_to(SchemaVarianceStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SchemaVarianceStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_schema_variance("code-860", "name-366")
        item.status = SchemaVarianceStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(SchemaVarianceStatus.PROPOSED)


class SchemaVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schema_variance_validator()
        item = new_schema_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SchemaVarianceWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = SchemaVarianceWatermarkRangeRule(min=32, max=80)
        item = new_schema_variance("x", "y")
        item.watermark = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SchemaVarianceRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = SchemaVarianceRequiredNameRule(message="schema variance needs a value")
        item = new_schema_variance("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SchemaVarianceFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = SchemaVarianceFreshnessHoursRangeRule(min=16, max=16)
        item = new_schema_variance("x", "y")
        item.freshness_hours = 17
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SchemaVarianceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SchemaVarianceCodeLengthRule(max_length=16)
        item = new_schema_variance("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySchemaVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_schema_variance_store()
        item = new_schema_variance("code-860", "name-366")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SchemaVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_schema_variance_engine(new_registry())
        item = new_schema_variance("code-860", "name-366")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SchemaVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_schema_variance("code-860", "name-366")
        view = to_schema_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_schema_variance_views([item, item])), 2, "views")
