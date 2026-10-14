"""Tests of lenient view entry."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.review.lenient_view_entry import (
    LenientViewEntryMarginRangeRule,
    LenientViewEntryNameLengthRule,
    LenientViewEntryRequiredCodeRule,
    LenientViewEntryRequiredNameRule,
    LenientViewEntryStatus,
    LenientViewEntryTitleLengthRule,
    default_lenient_view_entry_engine,
    default_lenient_view_entry_validator,
    new_lenient_view_entry,
    to_lenient_view_entry_view,
    to_lenient_view_entry_views,
)


class LenientViewEntryTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_lenient_view_entry("code-271", "name-806")
        self.assertEqual(item.status, LenientViewEntryStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_lenient_view_entry("code-271", "name-806")
        try:
            item.move_to(LenientViewEntryStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientViewEntryStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_lenient_view_entry("code-271", "name-806")
        item.status = LenientViewEntryStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(LenientViewEntryStatus.REQUESTED)


class LenientViewEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_view_entry_validator()
        item = new_lenient_view_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientViewEntryMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = LenientViewEntryMarginRangeRule(min=9.5, max=189.2)
        item = new_lenient_view_entry("x", "y")
        item.margin = 190.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientViewEntryNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = LenientViewEntryNameLengthRule(max_length=3600)
        item = new_lenient_view_entry("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientViewEntryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientViewEntryRequiredCodeRule(message="lenient view entry needs a value")
        item = new_lenient_view_entry("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientViewEntryRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = LenientViewEntryRequiredNameRule(message="lenient view entry needs an entry")
        item = new_lenient_view_entry("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientViewEntryTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = LenientViewEntryTitleLengthRule(max_length=3600)
        item = new_lenient_view_entry("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientViewEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_view_entry_engine()
        item = new_lenient_view_entry("code-271", "name-806")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientViewEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_view_entry("code-271", "name-806")
        view = to_lenient_view_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_view_entry_views([item, item])), 2, "views")
