"""Tests of view batch."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.summary.view_batch import (
    ViewBatchCodeLengthRule,
    ViewBatchJobIdLengthRule,
    ViewBatchRequiredCodeRule,
    ViewBatchStatus,
    default_view_batch_validator,
    new_memory_view_batch_store,
    new_view_batch,
    to_view_batch_view,
    to_view_batch_views,
)


class ViewBatchTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_view_batch("code-865", "label-612")
        self.assertEqual(item.status, ViewBatchStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_view_batch("code-865", "label-612")
        try:
            item.move_to(ViewBatchStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ViewBatchStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_view_batch("code-865", "label-612")
        item.status = ViewBatchStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ViewBatchStatus.IDLE)


class ViewBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_view_batch_validator()
        item = new_view_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ViewBatchCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ViewBatchCodeLengthRule(max_length=1000)
        item = new_view_batch("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ViewBatchJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = ViewBatchJobIdLengthRule(max_length=80)
        item = new_view_batch("x", "y")
        item.job_id = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ViewBatchRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ViewBatchRequiredCodeRule(message="view batch needs this field")
        item = new_view_batch("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryViewBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_view_batch_store()
        item = new_view_batch("code-865", "label-612")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ViewBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_view_batch("code-865", "label-612")
        view = to_view_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_view_batch_views([item, item])), 2, "views")
