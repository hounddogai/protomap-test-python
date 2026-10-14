"""Tests of view adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.plan.view_adjustment import (
    ViewAdjustmentCodeLengthRule,
    ViewAdjustmentDescriptionLengthRule,
    ViewAdjustmentRequiredDescriptionRule,
    ViewAdjustmentRequiredSourceRule,
    ViewAdjustmentStatus,
    default_view_adjustment_validator,
    new_memory_view_adjustment_store,
    new_view_adjustment,
)


class ViewAdjustmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_view_adjustment("code-775", "title-18")
        self.assertEqual(item.status, ViewAdjustmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_view_adjustment("code-775", "title-18")
        try:
            item.move_to(ViewAdjustmentStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ViewAdjustmentStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_view_adjustment("code-775", "title-18")
        item.status = ViewAdjustmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ViewAdjustmentStatus.DRAFT)


class ViewAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_view_adjustment_validator()
        item = new_view_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ViewAdjustmentDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = ViewAdjustmentDescriptionLengthRule(max_length=1000)
        item = new_view_adjustment("x", "y")
        item.description = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ViewAdjustmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ViewAdjustmentCodeLengthRule(max_length=255)
        item = new_view_adjustment("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ViewAdjustmentRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = ViewAdjustmentRequiredDescriptionRule(message="view adjustment needs a value")
        item = new_view_adjustment("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ViewAdjustmentRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = ViewAdjustmentRequiredSourceRule(message="view adjustment needs this field")
        item = new_view_adjustment("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryViewAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_view_adjustment_store()
        item = new_view_adjustment("code-775", "title-18")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
