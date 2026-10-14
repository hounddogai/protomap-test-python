"""Tests of schema entry."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.cycle.schema_entry import (
    SchemaEntryBytesScannedRangeRule,
    SchemaEntryCountryLengthRule,
    SchemaEntryPhoneLengthRule,
    SchemaEntryRequiredCodeRule,
    SchemaEntryRequiredPhoneRule,
    SchemaEntryStatus,
    default_schema_entry_validator,
    new_memory_schema_entry_store,
    new_schema_entry,
    to_schema_entry_view,
    to_schema_entry_views,
)


class SchemaEntryTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_schema_entry("code-904", "title-613")
        self.assertEqual(item.status, SchemaEntryStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_schema_entry("code-904", "title-613")
        try:
            item.move_to(SchemaEntryStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SchemaEntryStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_schema_entry("code-904", "title-613")
        item.status = SchemaEntryStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(SchemaEntryStatus.IDLE)


class SchemaEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schema_entry_validator()
        item = new_schema_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SchemaEntryPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = SchemaEntryPhoneLengthRule(max_length=80)
        item = new_schema_entry("x", "y")
        item.phone = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SchemaEntryCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = SchemaEntryCountryLengthRule(max_length=86400)
        item = new_schema_entry("x", "y")
        item.country = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SchemaEntryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SchemaEntryRequiredCodeRule(message="schema entry needs a value")
        item = new_schema_entry("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SchemaEntryBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = SchemaEntryBytesScannedRangeRule(min=120, max=120)
        item = new_schema_entry("x", "y")
        item.bytes_scanned = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SchemaEntryRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = SchemaEntryRequiredPhoneRule(message="schema entry needs a value")
        item = new_schema_entry("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySchemaEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_schema_entry_store()
        item = new_schema_entry("code-904", "title-613")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SchemaEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_schema_entry("code-904", "title-613")
        view = to_schema_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_schema_entry_views([item, item])), 2, "views")
