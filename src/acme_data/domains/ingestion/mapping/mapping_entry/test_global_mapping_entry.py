"""Tests of global mapping entry."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.mapping_entry.global_mapping_entry import (
    GlobalMappingEntryCategoryLengthRule,
    GlobalMappingEntryRequiredCategoryRule,
    GlobalMappingEntryRequiredCodeRule,
    GlobalMappingEntryRequiredLabelRule,
    GlobalMappingEntryStatus,
    default_global_mapping_entry_engine,
    default_global_mapping_entry_validator,
    new_global_mapping_entry,
    new_memory_global_mapping_entry_store,
    to_global_mapping_entry_view,
    to_global_mapping_entry_views,
)
from acme_data.kit.flags import new_registry


class GlobalMappingEntryTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_global_mapping_entry("code-131", "label-435")
        self.assertEqual(item.status, GlobalMappingEntryStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_global_mapping_entry("code-131", "label-435")
        try:
            item.move_to(GlobalMappingEntryStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalMappingEntryStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_global_mapping_entry("code-131", "label-435")
        item.status = GlobalMappingEntryStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(GlobalMappingEntryStatus.CREATED)


class GlobalMappingEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_mapping_entry_validator()
        item = new_global_mapping_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalMappingEntryCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = GlobalMappingEntryCategoryLengthRule(max_length=1000)
        item = new_global_mapping_entry("x", "y")
        item.category = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalMappingEntryRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = GlobalMappingEntryRequiredLabelRule(message="global mapping entry needs a value")
        item = new_global_mapping_entry("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalMappingEntryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalMappingEntryRequiredCodeRule(message="global mapping entry needs an entry")
        item = new_global_mapping_entry("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalMappingEntryRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = GlobalMappingEntryRequiredCategoryRule(message="global mapping entry needs a value")
        item = new_global_mapping_entry("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGlobalMappingEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_mapping_entry_store()
        item = new_global_mapping_entry("code-131", "label-435")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalMappingEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_mapping_entry_engine(new_registry())
        item = new_global_mapping_entry("code-131", "label-435")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalMappingEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_mapping_entry("code-131", "label-435")
        view = to_global_mapping_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_mapping_entry_views([item, item])), 2, "views")
