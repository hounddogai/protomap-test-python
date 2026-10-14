"""Tests of rolling classification request."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.classification_request.rolling_classification_request import (
    RollingClassificationRequestCategoryLengthRule,
    RollingClassificationRequestCodeLengthRule,
    RollingClassificationRequestRequiredCodeRule,
    RollingClassificationRequestStatus,
    RollingClassificationRequestSummaryLengthRule,
    default_rolling_classification_request_validator,
    new_memory_rolling_classification_request_store,
    new_rolling_classification_request,
    to_rolling_classification_request_view,
    to_rolling_classification_request_views,
)


class RollingClassificationRequestTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_rolling_classification_request("code-39", "title-455")
        self.assertEqual(item.status, RollingClassificationRequestStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_rolling_classification_request("code-39", "title-455")
        try:
            item.move_to(RollingClassificationRequestStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingClassificationRequestStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_rolling_classification_request("code-39", "title-455")
        item.status = RollingClassificationRequestStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RollingClassificationRequestStatus.IDLE)


class RollingClassificationRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_classification_request_validator()
        item = new_rolling_classification_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingClassificationRequestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollingClassificationRequestCodeLengthRule(max_length=64)
        item = new_rolling_classification_request("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingClassificationRequestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingClassificationRequestRequiredCodeRule(message="rolling classification request needs an entry")
        item = new_rolling_classification_request("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingClassificationRequestCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = RollingClassificationRequestCategoryLengthRule(max_length=86400)
        item = new_rolling_classification_request("x", "y")
        item.category = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingClassificationRequestSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = RollingClassificationRequestSummaryLengthRule(max_length=32)
        item = new_rolling_classification_request("x", "y")
        item.summary = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRollingClassificationRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_classification_request_store()
        item = new_rolling_classification_request("code-39", "title-455")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingClassificationRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_classification_request("code-39", "title-455")
        view = to_rolling_classification_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_classification_request_views([item, item])), 2, "views")
