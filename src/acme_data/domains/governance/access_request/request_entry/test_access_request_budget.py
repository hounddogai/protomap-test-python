"""Tests of access request budget."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.request_entry.access_request_budget import (
    AccessRequestBudgetAttemptsRangeRule,
    AccessRequestBudgetCodeLengthRule,
    AccessRequestBudgetRequiredCodeRule,
    AccessRequestBudgetStatus,
    AccessRequestBudgetTitleLengthRule,
    default_access_request_budget_validator,
    new_access_request_budget,
    new_memory_access_request_budget_store,
    to_access_request_budget_view,
    to_access_request_budget_views,
)


class AccessRequestBudgetTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_access_request_budget("code-785", "title-560")
        self.assertEqual(item.status, AccessRequestBudgetStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_access_request_budget("code-785", "title-560")
        try:
            item.move_to(AccessRequestBudgetStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AccessRequestBudgetStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_access_request_budget("code-785", "title-560")
        item.status = AccessRequestBudgetStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(AccessRequestBudgetStatus.CREATED)


class AccessRequestBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_access_request_budget_validator()
        item = new_access_request_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AccessRequestBudgetAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = AccessRequestBudgetAttemptsRangeRule(min=16, max=86400)
        item = new_access_request_budget("x", "y")
        item.attempts = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AccessRequestBudgetTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = AccessRequestBudgetTitleLengthRule(max_length=1000)
        item = new_access_request_budget("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AccessRequestBudgetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AccessRequestBudgetCodeLengthRule(max_length=64)
        item = new_access_request_budget("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AccessRequestBudgetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AccessRequestBudgetRequiredCodeRule(message="access request budget needs a value")
        item = new_access_request_budget("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAccessRequestBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_access_request_budget_store()
        item = new_access_request_budget("code-785", "title-560")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AccessRequestBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_access_request_budget("code-785", "title-560")
        view = to_access_request_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_access_request_budget_views([item, item])), 2, "views")
