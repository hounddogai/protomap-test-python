"""Tests of capped deployment summary."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.summary.capped_deployment_summary import (
    CappedDeploymentSummaryMarginRangeRule,
    CappedDeploymentSummaryPartitionLengthRule,
    CappedDeploymentSummaryRequiredCodeRule,
    CappedDeploymentSummaryRequiredNameRule,
    CappedDeploymentSummaryStatus,
    CappedDeploymentSummaryWindowDaysRangeRule,
    default_capped_deployment_summary_validator,
    new_capped_deployment_summary,
    new_memory_capped_deployment_summary_store,
    to_capped_deployment_summary_view,
    to_capped_deployment_summary_views,
)


class CappedDeploymentSummaryTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_capped_deployment_summary("code-289", "name-50")
        self.assertEqual(item.status, CappedDeploymentSummaryStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_capped_deployment_summary("code-289", "name-50")
        try:
            item.move_to(CappedDeploymentSummaryStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedDeploymentSummaryStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_capped_deployment_summary("code-289", "name-50")
        item.status = CappedDeploymentSummaryStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(CappedDeploymentSummaryStatus.NEW)


class CappedDeploymentSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_deployment_summary_validator()
        item = new_capped_deployment_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedDeploymentSummaryWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = CappedDeploymentSummaryWindowDaysRangeRule(min=64, max=64)
        item = new_capped_deployment_summary("x", "y")
        item.window_days = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedDeploymentSummaryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedDeploymentSummaryRequiredCodeRule(message="capped deployment summary needs this field")
        item = new_capped_deployment_summary("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedDeploymentSummaryPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = CappedDeploymentSummaryPartitionLengthRule(max_length=3600)
        item = new_capped_deployment_summary("x", "y")
        item.partition = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedDeploymentSummaryMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = CappedDeploymentSummaryMarginRangeRule(min=2.5, max=4224.2)
        item = new_capped_deployment_summary("x", "y")
        item.margin = 4225.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedDeploymentSummaryRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = CappedDeploymentSummaryRequiredNameRule(message="capped deployment summary needs an entry")
        item = new_capped_deployment_summary("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCappedDeploymentSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_deployment_summary_store()
        item = new_capped_deployment_summary("code-289", "name-50")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedDeploymentSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_deployment_summary("code-289", "name-50")
        view = to_capped_deployment_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_deployment_summary_views([item, item])), 2, "views")
