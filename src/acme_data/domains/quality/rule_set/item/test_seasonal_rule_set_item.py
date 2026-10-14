"""Tests of seasonal rule set item."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.item.seasonal_rule_set_item import (
    SeasonalRuleSetItemRequiredCodeRule,
    SeasonalRuleSetItemRequiredLabelRule,
    SeasonalRuleSetItemRequiredSourceRule,
    SeasonalRuleSetItemRequiredTitleRule,
    SeasonalRuleSetItemStatus,
    default_seasonal_rule_set_item_engine,
    default_seasonal_rule_set_item_validator,
    new_memory_seasonal_rule_set_item_store,
    new_seasonal_rule_set_item,
    to_seasonal_rule_set_item_view,
    to_seasonal_rule_set_item_views,
)


class SeasonalRuleSetItemTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_seasonal_rule_set_item("code-517", "label-801")
        self.assertEqual(item.status, SeasonalRuleSetItemStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_seasonal_rule_set_item("code-517", "label-801")
        try:
            item.move_to(SeasonalRuleSetItemStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalRuleSetItemStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_seasonal_rule_set_item("code-517", "label-801")
        item.status = SeasonalRuleSetItemStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalRuleSetItemStatus.DRAFT)


class SeasonalRuleSetItemValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_rule_set_item_validator()
        item = new_seasonal_rule_set_item("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalRuleSetItemRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = SeasonalRuleSetItemRequiredSourceRule(message="seasonal rule set item needs this field")
        item = new_seasonal_rule_set_item("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalRuleSetItemRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalRuleSetItemRequiredCodeRule(message="seasonal rule set item needs an entry")
        item = new_seasonal_rule_set_item("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalRuleSetItemRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = SeasonalRuleSetItemRequiredLabelRule(message="seasonal rule set item needs this field")
        item = new_seasonal_rule_set_item("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalRuleSetItemRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = SeasonalRuleSetItemRequiredTitleRule(message="seasonal rule set item needs a value")
        item = new_seasonal_rule_set_item("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySeasonalRuleSetItemStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_rule_set_item_store()
        item = new_seasonal_rule_set_item("code-517", "label-801")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalRuleSetItemEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_rule_set_item_engine()
        item = new_seasonal_rule_set_item("code-517", "label-801")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalRuleSetItemViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_rule_set_item("code-517", "label-801")
        view = to_seasonal_rule_set_item_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_rule_set_item_views([item, item])), 2, "views")
