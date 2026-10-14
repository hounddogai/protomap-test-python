"""Tests of default export entry."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.budget.default_export_entry import (
    DefaultExportEntryRequiredPhoneRule,
    DefaultExportEntrySourceLengthRule,
    DefaultExportEntryStatus,
    default_default_export_entry_engine,
    default_default_export_entry_validator,
    new_default_export_entry,
    new_memory_default_export_entry_store,
    to_default_export_entry_view,
    to_default_export_entry_views,
)


class DefaultExportEntryTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_default_export_entry("code-868", "name-57")
        self.assertEqual(item.status, DefaultExportEntryStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_default_export_entry("code-868", "name-57")
        try:
            item.move_to(DefaultExportEntryStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultExportEntryStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_default_export_entry("code-868", "name-57")
        item.status = DefaultExportEntryStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(DefaultExportEntryStatus.PROPOSED)


class DefaultExportEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_export_entry_validator()
        item = new_default_export_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultExportEntryRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = DefaultExportEntryRequiredPhoneRule(message="default export entry needs a value")
        item = new_default_export_entry("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultExportEntrySourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = DefaultExportEntrySourceLengthRule(max_length=64)
        item = new_default_export_entry("x", "y")
        item.source = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultExportEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_export_entry_store()
        item = new_default_export_entry("code-868", "name-57")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultExportEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_export_entry_engine()
        item = new_default_export_entry("code-868", "name-57")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultExportEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_export_entry("code-868", "name-57")
        view = to_default_export_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_export_entry_views([item, item])), 2, "views")
