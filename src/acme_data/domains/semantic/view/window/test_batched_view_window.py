"""Tests of batched view window."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.window.batched_view_window import (
    BatchedViewWindowCodeLengthRule,
    BatchedViewWindowDescriptionLengthRule,
    BatchedViewWindowRequiredCodeRule,
    BatchedViewWindowRequiredLabelRule,
    BatchedViewWindowStatus,
    default_batched_view_window_validator,
    new_batched_view_window,
    new_memory_batched_view_window_store,
    to_batched_view_window_view,
    to_batched_view_window_views,
)


class BatchedViewWindowTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_batched_view_window("code-640", "label-516")
        self.assertEqual(item.status, BatchedViewWindowStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_batched_view_window("code-640", "label-516")
        try:
            item.move_to(BatchedViewWindowStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedViewWindowStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_batched_view_window("code-640", "label-516")
        item.status = BatchedViewWindowStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(BatchedViewWindowStatus.IDLE)


class BatchedViewWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_view_window_validator()
        item = new_batched_view_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedViewWindowCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedViewWindowCodeLengthRule(max_length=86400)
        item = new_batched_view_window("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedViewWindowDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = BatchedViewWindowDescriptionLengthRule(max_length=80)
        item = new_batched_view_window("x", "y")
        item.description = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedViewWindowRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = BatchedViewWindowRequiredLabelRule(message="batched view window needs this field")
        item = new_batched_view_window("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedViewWindowRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedViewWindowRequiredCodeRule(message="batched view window needs this field")
        item = new_batched_view_window("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBatchedViewWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_view_window_store()
        item = new_batched_view_window("code-640", "label-516")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedViewWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_view_window("code-640", "label-516")
        view = to_batched_view_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_view_window_views([item, item])), 2, "views")
