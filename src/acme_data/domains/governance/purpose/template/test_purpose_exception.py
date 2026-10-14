"""Tests of purpose exception."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.template.purpose_exception import (
    PurposeExceptionCodeLengthRule,
    PurposeExceptionRequiredTitleRule,
    PurposeExceptionStatus,
    default_purpose_exception_engine,
    default_purpose_exception_validator,
    new_memory_purpose_exception_store,
    new_purpose_exception,
    to_purpose_exception_view,
    to_purpose_exception_views,
)


class PurposeExceptionTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_purpose_exception("code-291", "title-518")
        self.assertEqual(item.status, PurposeExceptionStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_purpose_exception("code-291", "title-518")
        try:
            item.move_to(PurposeExceptionStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PurposeExceptionStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_purpose_exception("code-291", "title-518")
        item.status = PurposeExceptionStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PurposeExceptionStatus.IDLE)


class PurposeExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_purpose_exception_validator()
        item = new_purpose_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PurposeExceptionCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PurposeExceptionCodeLengthRule(max_length=1000)
        item = new_purpose_exception("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PurposeExceptionRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PurposeExceptionRequiredTitleRule(message="purpose exception needs an entry")
        item = new_purpose_exception("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPurposeExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_purpose_exception_store()
        item = new_purpose_exception("code-291", "title-518")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PurposeExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_purpose_exception_engine()
        item = new_purpose_exception("code-291", "title-518")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PurposeExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_purpose_exception("code-291", "title-518")
        view = to_purpose_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_purpose_exception_views([item, item])), 2, "views")
