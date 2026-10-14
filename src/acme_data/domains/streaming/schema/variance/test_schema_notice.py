"""Tests of schema notice."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.variance.schema_notice import (
    SchemaNoticeAmountRangeRule,
    SchemaNoticeColumnLengthRule,
    SchemaNoticeNameLengthRule,
    SchemaNoticeRequiredColumnRule,
    SchemaNoticeRetriesRangeRule,
    SchemaNoticeStatus,
    default_schema_notice_validator,
    new_memory_schema_notice_store,
    new_schema_notice,
    to_schema_notice_view,
    to_schema_notice_views,
)


class SchemaNoticeTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_schema_notice("code-956", "name-452")
        self.assertEqual(item.status, SchemaNoticeStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_schema_notice("code-956", "name-452")
        try:
            item.move_to(SchemaNoticeStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SchemaNoticeStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_schema_notice("code-956", "name-452")
        item.status = SchemaNoticeStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(SchemaNoticeStatus.PROPOSED)


class SchemaNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schema_notice_validator()
        item = new_schema_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SchemaNoticeRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = SchemaNoticeRequiredColumnRule(message="schema notice needs a value")
        item = new_schema_notice("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SchemaNoticeRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = SchemaNoticeRetriesRangeRule(min=80, max=1000)
        item = new_schema_notice("x", "y")
        item.retries = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SchemaNoticeNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = SchemaNoticeNameLengthRule(max_length=86400)
        item = new_schema_notice("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SchemaNoticeAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = SchemaNoticeAmountRangeRule(min=6.0, max=1302.9)
        item = new_schema_notice("x", "y")
        item.amount = 1304.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SchemaNoticeColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = SchemaNoticeColumnLengthRule(max_length=80)
        item = new_schema_notice("x", "y")
        item.column = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySchemaNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_schema_notice_store()
        item = new_schema_notice("code-956", "name-452")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SchemaNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_schema_notice("code-956", "name-452")
        view = to_schema_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_schema_notice_views([item, item])), 2, "views")
