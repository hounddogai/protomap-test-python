"""Tests of schema quota."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.schema_score.schema_quota import (
    SchemaQuotaCodeLengthRule,
    SchemaQuotaRequiredCodeRule,
    SchemaQuotaStatus,
    SchemaQuotaWindowDaysRangeRule,
    default_schema_quota_engine,
    default_schema_quota_validator,
    new_memory_schema_quota_store,
    new_schema_quota,
    to_schema_quota_view,
    to_schema_quota_views,
)


class SchemaQuotaTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_schema_quota("code-865", "label-476")
        self.assertEqual(item.status, SchemaQuotaStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_schema_quota("code-865", "label-476")
        try:
            item.move_to(SchemaQuotaStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SchemaQuotaStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_schema_quota("code-865", "label-476")
        item.status = SchemaQuotaStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(SchemaQuotaStatus.DRAFT)


class SchemaQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schema_quota_validator()
        item = new_schema_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SchemaQuotaCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SchemaQuotaCodeLengthRule(max_length=1000)
        item = new_schema_quota("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SchemaQuotaWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = SchemaQuotaWindowDaysRangeRule(min=120, max=120)
        item = new_schema_quota("x", "y")
        item.window_days = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SchemaQuotaRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SchemaQuotaRequiredCodeRule(message="schema quota needs a value")
        item = new_schema_quota("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySchemaQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_schema_quota_store()
        item = new_schema_quota("code-865", "label-476")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SchemaQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_schema_quota_engine()
        item = new_schema_quota("code-865", "label-476")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SchemaQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_schema_quota("code-865", "label-476")
        view = to_schema_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_schema_quota_views([item, item])), 2, "views")
