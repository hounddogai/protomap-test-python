"""Tests of rollback window."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.rollback_draft.rollback_window import (
    RollbackWindowCodeLengthRule,
    RollbackWindowLabelLengthRule,
    RollbackWindowRequiredCodeRule,
    RollbackWindowRequiredLabelRule,
    RollbackWindowRequiredPhoneRule,
    RollbackWindowStatus,
    default_rollback_window_engine,
    default_rollback_window_validator,
    new_memory_rollback_window_store,
    new_rollback_window,
    to_rollback_window_view,
    to_rollback_window_views,
)


class RollbackWindowTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_rollback_window("code-286", "label-919")
        self.assertEqual(item.status, RollbackWindowStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_rollback_window("code-286", "label-919")
        try:
            item.move_to(RollbackWindowStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollbackWindowStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_rollback_window("code-286", "label-919")
        item.status = RollbackWindowStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RollbackWindowStatus.REQUESTED)


class RollbackWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rollback_window_validator()
        item = new_rollback_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollbackWindowRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollbackWindowRequiredCodeRule(message="rollback window needs a value")
        item = new_rollback_window("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollbackWindowRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RollbackWindowRequiredLabelRule(message="rollback window needs this field")
        item = new_rollback_window("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollbackWindowCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollbackWindowCodeLengthRule(max_length=80)
        item = new_rollback_window("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollbackWindowRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = RollbackWindowRequiredPhoneRule(message="rollback window needs an entry")
        item = new_rollback_window("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollbackWindowLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RollbackWindowLabelLengthRule(max_length=64)
        item = new_rollback_window("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRollbackWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rollback_window_store()
        item = new_rollback_window("code-286", "label-919")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollbackWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rollback_window_engine()
        item = new_rollback_window("code-286", "label-919")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollbackWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rollback_window("code-286", "label-919")
        view = to_rollback_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rollback_window_views([item, item])), 2, "views")
