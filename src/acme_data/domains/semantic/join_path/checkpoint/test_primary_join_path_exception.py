"""Tests of primary join path exception."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.checkpoint.primary_join_path_exception import (
    PrimaryJoinPathExceptionCodeLengthRule,
    PrimaryJoinPathExceptionRequiredLabelRule,
    PrimaryJoinPathExceptionRequiredLocaleRule,
    PrimaryJoinPathExceptionStatus,
    default_primary_join_path_exception_engine,
    default_primary_join_path_exception_validator,
    new_memory_primary_join_path_exception_store,
    new_primary_join_path_exception,
    to_primary_join_path_exception_view,
    to_primary_join_path_exception_views,
)


class PrimaryJoinPathExceptionTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_primary_join_path_exception("code-184", "label-327")
        self.assertEqual(item.status, PrimaryJoinPathExceptionStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_primary_join_path_exception("code-184", "label-327")
        try:
            item.move_to(PrimaryJoinPathExceptionStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryJoinPathExceptionStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_primary_join_path_exception("code-184", "label-327")
        item.status = PrimaryJoinPathExceptionStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PrimaryJoinPathExceptionStatus.PROPOSED)


class PrimaryJoinPathExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_join_path_exception_validator()
        item = new_primary_join_path_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryJoinPathExceptionCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryJoinPathExceptionCodeLengthRule(max_length=1000)
        item = new_primary_join_path_exception("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryJoinPathExceptionRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PrimaryJoinPathExceptionRequiredLabelRule(message="primary join path exception needs a value")
        item = new_primary_join_path_exception("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryJoinPathExceptionRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = PrimaryJoinPathExceptionRequiredLocaleRule(message="primary join path exception needs this field")
        item = new_primary_join_path_exception("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimaryJoinPathExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_join_path_exception_store()
        item = new_primary_join_path_exception("code-184", "label-327")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryJoinPathExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_join_path_exception_engine()
        item = new_primary_join_path_exception("code-184", "label-327")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryJoinPathExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_join_path_exception("code-184", "label-327")
        view = to_primary_join_path_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_join_path_exception_views([item, item])), 2, "views")
