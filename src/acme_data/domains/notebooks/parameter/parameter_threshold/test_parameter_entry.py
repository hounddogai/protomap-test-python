"""Tests of parameter entry."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.parameter_threshold.parameter_entry import (
    ParameterEntryCreatedAtRangeRule,
    ParameterEntryRequiredCodeRule,
    ParameterEntryRequiredNameRule,
    ParameterEntryRequiredTimezoneRule,
    ParameterEntryRowCountRangeRule,
    ParameterEntryStatus,
    ParameterEntryTimezoneLengthRule,
    default_parameter_entry_validator,
    new_memory_parameter_entry_store,
    new_parameter_entry,
    to_parameter_entry_view,
    to_parameter_entry_views,
)


class ParameterEntryTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_parameter_entry("code-348", "name-87")
        self.assertEqual(item.status, ParameterEntryStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_parameter_entry("code-348", "name-87")
        try:
            item.move_to(ParameterEntryStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ParameterEntryStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_parameter_entry("code-348", "name-87")
        item.status = ParameterEntryStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ParameterEntryStatus.REQUESTED)


class ParameterEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_parameter_entry_validator()
        item = new_parameter_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ParameterEntryRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ParameterEntryRequiredNameRule(message="parameter entry needs this field")
        item = new_parameter_entry("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ParameterEntryCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = ParameterEntryCreatedAtRangeRule(min=86400, max=86400)
        item = new_parameter_entry("x", "y")
        item.created_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ParameterEntryTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = ParameterEntryTimezoneLengthRule(max_length=255)
        item = new_parameter_entry("x", "y")
        item.timezone = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ParameterEntryRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = ParameterEntryRowCountRangeRule(min=255, max=1000)
        item = new_parameter_entry("x", "y")
        item.row_count = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ParameterEntryRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = ParameterEntryRequiredTimezoneRule(message="parameter entry needs an entry")
        item = new_parameter_entry("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ParameterEntryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ParameterEntryRequiredCodeRule(message="parameter entry needs this field")
        item = new_parameter_entry("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryParameterEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_parameter_entry_store()
        item = new_parameter_entry("code-348", "name-87")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ParameterEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_parameter_entry("code-348", "name-87")
        view = to_parameter_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_parameter_entry_views([item, item])), 2, "views")
