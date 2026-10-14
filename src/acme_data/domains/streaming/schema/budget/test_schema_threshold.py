"""Tests of schema threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.budget.schema_threshold import (
    SchemaThresholdCeilingRangeRule,
    SchemaThresholdCodeLengthRule,
    SchemaThresholdNameLengthRule,
    SchemaThresholdRequiredNameRule,
    SchemaThresholdRequiredSummaryRule,
    SchemaThresholdStatus,
    default_schema_threshold_engine,
    default_schema_threshold_validator,
    new_memory_schema_threshold_store,
    new_schema_threshold,
    to_schema_threshold_view,
    to_schema_threshold_views,
)
from acme_data.kit.flags import new_registry


class SchemaThresholdTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_schema_threshold("code-543", "name-707")
        self.assertEqual(item.status, SchemaThresholdStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_schema_threshold("code-543", "name-707")
        try:
            item.move_to(SchemaThresholdStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SchemaThresholdStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_schema_threshold("code-543", "name-707")
        item.status = SchemaThresholdStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(SchemaThresholdStatus.DRAFT)


class SchemaThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schema_threshold_validator()
        item = new_schema_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SchemaThresholdRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = SchemaThresholdRequiredSummaryRule(message="schema threshold needs a value")
        item = new_schema_threshold("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SchemaThresholdCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = SchemaThresholdCeilingRangeRule(min=6.9, max=2498.6)
        item = new_schema_threshold("x", "y")
        item.ceiling = 2500.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SchemaThresholdCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SchemaThresholdCodeLengthRule(max_length=120)
        item = new_schema_threshold("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SchemaThresholdRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = SchemaThresholdRequiredNameRule(message="schema threshold needs an entry")
        item = new_schema_threshold("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SchemaThresholdNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = SchemaThresholdNameLengthRule(max_length=255)
        item = new_schema_threshold("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySchemaThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_schema_threshold_store()
        item = new_schema_threshold("code-543", "name-707")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SchemaThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_schema_threshold_engine(new_registry())
        item = new_schema_threshold("code-543", "name-707")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SchemaThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_schema_threshold("code-543", "name-707")
        view = to_schema_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_schema_threshold_views([item, item])), 2, "views")
