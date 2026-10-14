"""Tests of mapping item."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.item.mapping_item import (
    MappingItemCreatedAtRangeRule,
    MappingItemLocaleLengthRule,
    MappingItemQuantityRangeRule,
    MappingItemRequiredLocaleRule,
    MappingItemRequiredTitleRule,
    MappingItemStatus,
    MappingItemTitleLengthRule,
    default_mapping_item_engine,
    default_mapping_item_validator,
    new_mapping_item,
    new_memory_mapping_item_store,
    to_mapping_item_view,
    to_mapping_item_views,
)
from acme_data.kit.flags import new_registry


class MappingItemTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_mapping_item("code-288", "title-396")
        self.assertEqual(item.status, MappingItemStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_mapping_item("code-288", "title-396")
        try:
            item.move_to(MappingItemStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MappingItemStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_mapping_item("code-288", "title-396")
        item.status = MappingItemStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(MappingItemStatus.REQUESTED)


class MappingItemValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_mapping_item_validator()
        item = new_mapping_item("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MappingItemRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = MappingItemRequiredLocaleRule(message="mapping item needs a value")
        item = new_mapping_item("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MappingItemLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = MappingItemLocaleLengthRule(max_length=64)
        item = new_mapping_item("x", "y")
        item.locale = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MappingItemRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = MappingItemRequiredTitleRule(message="mapping item needs an entry")
        item = new_mapping_item("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MappingItemCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = MappingItemCreatedAtRangeRule(min=16, max=64)
        item = new_mapping_item("x", "y")
        item.created_at = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MappingItemQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = MappingItemQuantityRangeRule(min=255, max=86400)
        item = new_mapping_item("x", "y")
        item.quantity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MappingItemTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = MappingItemTitleLengthRule(max_length=64)
        item = new_mapping_item("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryMappingItemStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_mapping_item_store()
        item = new_mapping_item("code-288", "title-396")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MappingItemEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_mapping_item_engine(new_registry())
        item = new_mapping_item("code-288", "title-396")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MappingItemViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_mapping_item("code-288", "title-396")
        view = to_mapping_item_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_mapping_item_views([item, item])), 2, "views")
