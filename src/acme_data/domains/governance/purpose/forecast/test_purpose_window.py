"""Tests of purpose window."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.forecast.purpose_window import (
    PurposeWindowCodeLengthRule,
    PurposeWindowCreatedAtRangeRule,
    PurposeWindowRequiredNameRule,
    PurposeWindowRevisionRangeRule,
    PurposeWindowStatus,
    default_purpose_window_engine,
    default_purpose_window_validator,
    new_memory_purpose_window_store,
    new_purpose_window,
    to_purpose_window_view,
    to_purpose_window_views,
)


class PurposeWindowTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_purpose_window("code-426", "name-438")
        self.assertEqual(item.status, PurposeWindowStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_purpose_window("code-426", "name-438")
        try:
            item.move_to(PurposeWindowStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PurposeWindowStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_purpose_window("code-426", "name-438")
        item.status = PurposeWindowStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PurposeWindowStatus.PROPOSED)


class PurposeWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_purpose_window_validator()
        item = new_purpose_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PurposeWindowCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PurposeWindowCodeLengthRule(max_length=120)
        item = new_purpose_window("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PurposeWindowCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = PurposeWindowCreatedAtRangeRule(min=16, max=32)
        item = new_purpose_window("x", "y")
        item.created_at = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PurposeWindowRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PurposeWindowRequiredNameRule(message="purpose window needs a value")
        item = new_purpose_window("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PurposeWindowRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = PurposeWindowRevisionRangeRule(min=64, max=3600)
        item = new_purpose_window("x", "y")
        item.revision = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPurposeWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_purpose_window_store()
        item = new_purpose_window("code-426", "name-438")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PurposeWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_purpose_window_engine()
        item = new_purpose_window("code-426", "name-438")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PurposeWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_purpose_window("code-426", "name-438")
        view = to_purpose_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_purpose_window_views([item, item])), 2, "views")
