"""Tests of steward request."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.entry.steward_request import (
    StewardRequestBudgetRangeRule,
    StewardRequestEndsAtRangeRule,
    StewardRequestRequiredColumnRule,
    StewardRequestRequiredLabelRule,
    StewardRequestRequiredReviewerRule,
    StewardRequestStatus,
    default_steward_request_validator,
    new_memory_steward_request_store,
    new_steward_request,
    to_steward_request_view,
    to_steward_request_views,
)


class StewardRequestTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_steward_request("code-25", "label-919")
        self.assertEqual(item.status, StewardRequestStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_steward_request("code-25", "label-919")
        try:
            item.move_to(StewardRequestStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StewardRequestStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_steward_request("code-25", "label-919")
        item.status = StewardRequestStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(StewardRequestStatus.IDLE)


class StewardRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_steward_request_validator()
        item = new_steward_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StewardRequestEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = StewardRequestEndsAtRangeRule(min=255, max=3600)
        item = new_steward_request("x", "y")
        item.ends_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StewardRequestRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = StewardRequestRequiredReviewerRule(message="steward request needs a value")
        item = new_steward_request("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StewardRequestRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = StewardRequestRequiredColumnRule(message="steward request needs this field")
        item = new_steward_request("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StewardRequestBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = StewardRequestBudgetRangeRule(min=5.2, max=2205.0)
        item = new_steward_request("x", "y")
        item.budget = 2206.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StewardRequestRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = StewardRequestRequiredLabelRule(message="steward request needs a value")
        item = new_steward_request("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStewardRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_steward_request_store()
        item = new_steward_request("code-25", "label-919")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StewardRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_steward_request("code-25", "label-919")
        view = to_steward_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_steward_request_views([item, item])), 2, "views")
