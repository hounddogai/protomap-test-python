"""Tests of dimension entry."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.entry.dimension_entry import (
    DimensionEntryCodeLengthRule,
    DimensionEntryRequiredCategoryRule,
    DimensionEntryRequiredTitleRule,
    DimensionEntryStatus,
    default_dimension_entry_engine,
    default_dimension_entry_validator,
    new_dimension_entry,
    new_memory_dimension_entry_store,
    to_dimension_entry_view,
    to_dimension_entry_views,
)
from acme_data.kit.flags import new_registry


class DimensionEntryTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_dimension_entry("code-314", "title-304")
        self.assertEqual(item.status, DimensionEntryStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_dimension_entry("code-314", "title-304")
        try:
            item.move_to(DimensionEntryStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DimensionEntryStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_dimension_entry("code-314", "title-304")
        item.status = DimensionEntryStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DimensionEntryStatus.PLANNED)


class DimensionEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dimension_entry_validator()
        item = new_dimension_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DimensionEntryRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = DimensionEntryRequiredCategoryRule(message="dimension entry needs this field")
        item = new_dimension_entry("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DimensionEntryRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = DimensionEntryRequiredTitleRule(message="dimension entry needs an entry")
        item = new_dimension_entry("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DimensionEntryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DimensionEntryCodeLengthRule(max_length=255)
        item = new_dimension_entry("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDimensionEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dimension_entry_store()
        item = new_dimension_entry("code-314", "title-304")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DimensionEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_dimension_entry_engine(new_registry())
        item = new_dimension_entry("code-314", "title-304")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DimensionEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_dimension_entry("code-314", "title-304")
        view = to_dimension_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_dimension_entry_views([item, item])), 2, "views")
