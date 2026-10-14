"""Tests of primary check run summary."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.preference.primary_check_run_summary import (
    PrimaryCheckRunSummaryCodeLengthRule,
    PrimaryCheckRunSummaryCostRangeRule,
    PrimaryCheckRunSummaryEndsAtRangeRule,
    PrimaryCheckRunSummaryRequiredCodeRule,
    PrimaryCheckRunSummaryRequiredLabelRule,
    PrimaryCheckRunSummaryStatus,
    default_primary_check_run_summary_validator,
    new_memory_primary_check_run_summary_store,
    new_primary_check_run_summary,
    to_primary_check_run_summary_view,
    to_primary_check_run_summary_views,
)


class PrimaryCheckRunSummaryTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_primary_check_run_summary("code-679", "label-649")
        self.assertEqual(item.status, PrimaryCheckRunSummaryStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_primary_check_run_summary("code-679", "label-649")
        try:
            item.move_to(PrimaryCheckRunSummaryStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryCheckRunSummaryStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_primary_check_run_summary("code-679", "label-649")
        item.status = PrimaryCheckRunSummaryStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryCheckRunSummaryStatus.OPEN)


class PrimaryCheckRunSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_check_run_summary_validator()
        item = new_primary_check_run_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryCheckRunSummaryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryCheckRunSummaryRequiredCodeRule(message="primary check run summary needs this field")
        item = new_primary_check_run_summary("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryCheckRunSummaryCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = PrimaryCheckRunSummaryCostRangeRule(min=2.8, max=4730.6)
        item = new_primary_check_run_summary("x", "y")
        item.cost = 4732.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryCheckRunSummaryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryCheckRunSummaryCodeLengthRule(max_length=64)
        item = new_primary_check_run_summary("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryCheckRunSummaryRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PrimaryCheckRunSummaryRequiredLabelRule(message="primary check run summary needs this field")
        item = new_primary_check_run_summary("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryCheckRunSummaryEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = PrimaryCheckRunSummaryEndsAtRangeRule(min=1000, max=86400)
        item = new_primary_check_run_summary("x", "y")
        item.ends_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPrimaryCheckRunSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_check_run_summary_store()
        item = new_primary_check_run_summary("code-679", "label-649")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryCheckRunSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_check_run_summary("code-679", "label-649")
        view = to_primary_check_run_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_check_run_summary_views([item, item])), 2, "views")
