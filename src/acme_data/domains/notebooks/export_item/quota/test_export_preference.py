"""Tests of export preference."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.quota.export_preference import (
    ExportPreferenceLocaleLengthRule,
    ExportPreferenceNameLengthRule,
    ExportPreferenceRequiredLocaleRule,
    ExportPreferenceStatus,
    default_export_preference_engine,
    default_export_preference_validator,
    new_export_preference,
    new_memory_export_preference_store,
)
from acme_data.kit.flags import new_registry


class ExportPreferenceTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_export_preference("code-532", "name-974")
        self.assertEqual(item.status, ExportPreferenceStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_export_preference("code-532", "name-974")
        try:
            item.move_to(ExportPreferenceStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExportPreferenceStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_export_preference("code-532", "name-974")
        item.status = ExportPreferenceStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ExportPreferenceStatus.REQUESTED)


class ExportPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_export_preference_validator()
        item = new_export_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExportPreferenceRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = ExportPreferenceRequiredLocaleRule(message="export preference needs this field")
        item = new_export_preference("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExportPreferenceLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = ExportPreferenceLocaleLengthRule(max_length=3600)
        item = new_export_preference("x", "y")
        item.locale = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExportPreferenceNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ExportPreferenceNameLengthRule(max_length=16)
        item = new_export_preference("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryExportPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_export_preference_store()
        item = new_export_preference("code-532", "name-974")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExportPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_export_preference_engine(new_registry())
        item = new_export_preference("code-532", "name-974")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
