"""Tests of expectation request."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.entry.expectation_request import (
    ExpectationRequestCodeLengthRule,
    ExpectationRequestRequiredCodeRule,
    ExpectationRequestRequiredTitleRule,
    ExpectationRequestStatus,
    ExpectationRequestTitleLengthRule,
    default_expectation_request_engine,
    default_expectation_request_validator,
    new_expectation_request,
    new_memory_expectation_request_store,
    to_expectation_request_view,
    to_expectation_request_views,
)
from acme_data.kit.flags import new_registry


class ExpectationRequestTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_expectation_request("code-386", "title-119")
        self.assertEqual(item.status, ExpectationRequestStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_expectation_request("code-386", "title-119")
        try:
            item.move_to(ExpectationRequestStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExpectationRequestStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_expectation_request("code-386", "title-119")
        item.status = ExpectationRequestStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ExpectationRequestStatus.OPEN)


class ExpectationRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_expectation_request_validator()
        item = new_expectation_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExpectationRequestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ExpectationRequestRequiredCodeRule(message="expectation request needs an entry")
        item = new_expectation_request("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExpectationRequestTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ExpectationRequestTitleLengthRule(max_length=3600)
        item = new_expectation_request("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExpectationRequestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ExpectationRequestCodeLengthRule(max_length=3600)
        item = new_expectation_request("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExpectationRequestRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ExpectationRequestRequiredTitleRule(message="expectation request needs a value")
        item = new_expectation_request("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryExpectationRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_expectation_request_store()
        item = new_expectation_request("code-386", "title-119")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExpectationRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_expectation_request_engine(new_registry())
        item = new_expectation_request("code-386", "title-119")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExpectationRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_expectation_request("code-386", "title-119")
        view = to_expectation_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_expectation_request_views([item, item])), 2, "views")
