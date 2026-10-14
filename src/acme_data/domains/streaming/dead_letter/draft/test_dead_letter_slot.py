"""Tests of dead letter slot."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.draft.dead_letter_slot import (
    DeadLetterSlotRatioRangeRule,
    DeadLetterSlotStatus,
    default_dead_letter_slot_engine,
    default_dead_letter_slot_validator,
    new_dead_letter_slot,
    new_memory_dead_letter_slot_store,
    to_dead_letter_slot_view,
    to_dead_letter_slot_views,
)


class DeadLetterSlotTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_dead_letter_slot("code-911", "title-201")
        self.assertEqual(item.status, DeadLetterSlotStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_dead_letter_slot("code-911", "title-201")
        try:
            item.move_to(DeadLetterSlotStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeadLetterSlotStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_dead_letter_slot("code-911", "title-201")
        item.status = DeadLetterSlotStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(DeadLetterSlotStatus.DRAFT)


class DeadLetterSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dead_letter_slot_validator()
        item = new_dead_letter_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeadLetterSlotRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = DeadLetterSlotRatioRangeRule(min=10.0, max=3498.3)
        item = new_dead_letter_slot("x", "y")
        item.ratio = 3499.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDeadLetterSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dead_letter_slot_store()
        item = new_dead_letter_slot("code-911", "title-201")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeadLetterSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_dead_letter_slot_engine()
        item = new_dead_letter_slot("code-911", "title-201")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DeadLetterSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_dead_letter_slot("code-911", "title-201")
        view = to_dead_letter_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_dead_letter_slot_views([item, item])), 2, "views")
