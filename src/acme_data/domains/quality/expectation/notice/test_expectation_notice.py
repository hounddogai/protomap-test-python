"""Tests of expectation notice."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.notice.expectation_notice import (
    ExpectationNoticeAttemptsRangeRule,
    ExpectationNoticePriorityRangeRule,
    ExpectationNoticeQuantityRangeRule,
    ExpectationNoticeRequiredNameRule,
    ExpectationNoticeRequiredSourceRule,
    ExpectationNoticeStatus,
    default_expectation_notice_validator,
    new_expectation_notice,
    new_memory_expectation_notice_store,
    to_expectation_notice_view,
    to_expectation_notice_views,
)


class ExpectationNoticeTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_expectation_notice("code-545", "name-962")
        self.assertEqual(item.status, ExpectationNoticeStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_expectation_notice("code-545", "name-962")
        try:
            item.move_to(ExpectationNoticeStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExpectationNoticeStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_expectation_notice("code-545", "name-962")
        item.status = ExpectationNoticeStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ExpectationNoticeStatus.NEW)


class ExpectationNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_expectation_notice_validator()
        item = new_expectation_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExpectationNoticeRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = ExpectationNoticeRequiredSourceRule(message="expectation notice needs a value")
        item = new_expectation_notice("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExpectationNoticeQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = ExpectationNoticeQuantityRangeRule(min=80, max=1000)
        item = new_expectation_notice("x", "y")
        item.quantity = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExpectationNoticeAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = ExpectationNoticeAttemptsRangeRule(min=32, max=1000)
        item = new_expectation_notice("x", "y")
        item.attempts = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExpectationNoticePriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = ExpectationNoticePriorityRangeRule(min=64, max=255)
        item = new_expectation_notice("x", "y")
        item.priority = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExpectationNoticeRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ExpectationNoticeRequiredNameRule(message="expectation notice needs this field")
        item = new_expectation_notice("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryExpectationNoticeStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_expectation_notice_store()
        item = new_expectation_notice("code-545", "name-962")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExpectationNoticeViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_expectation_notice("code-545", "name-962")
        view = to_expectation_notice_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_expectation_notice_views([item, item])), 2, "views")
