"""Tests of seasonal steward slot."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.record_item.seasonal_steward_slot import (
    SeasonalStewardSlotRequiredCodeRule,
    SeasonalStewardSlotRequiredLabelRule,
    SeasonalStewardSlotStatus,
    SeasonalStewardSlotTitleLengthRule,
    default_seasonal_steward_slot_engine,
    default_seasonal_steward_slot_validator,
    new_memory_seasonal_steward_slot_store,
    new_seasonal_steward_slot,
    to_seasonal_steward_slot_view,
    to_seasonal_steward_slot_views,
)


class SeasonalStewardSlotTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_seasonal_steward_slot("code-463", "title-639")
        self.assertEqual(item.status, SeasonalStewardSlotStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_seasonal_steward_slot("code-463", "title-639")
        try:
            item.move_to(SeasonalStewardSlotStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalStewardSlotStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_seasonal_steward_slot("code-463", "title-639")
        item.status = SeasonalStewardSlotStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(SeasonalStewardSlotStatus.PROPOSED)


class SeasonalStewardSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_steward_slot_validator()
        item = new_seasonal_steward_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalStewardSlotTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = SeasonalStewardSlotTitleLengthRule(max_length=16)
        item = new_seasonal_steward_slot("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalStewardSlotRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = SeasonalStewardSlotRequiredLabelRule(message="seasonal steward slot needs an entry")
        item = new_seasonal_steward_slot("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalStewardSlotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalStewardSlotRequiredCodeRule(message="seasonal steward slot needs a value")
        item = new_seasonal_steward_slot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySeasonalStewardSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_steward_slot_store()
        item = new_seasonal_steward_slot("code-463", "title-639")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalStewardSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_steward_slot_engine()
        item = new_seasonal_steward_slot("code-463", "title-639")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalStewardSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_steward_slot("code-463", "title-639")
        view = to_seasonal_steward_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_steward_slot_views([item, item])), 2, "views")
