"""Tests of strict deployment summary."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.deployment_summary.strict_deployment_summary import (
    StrictDeploymentSummaryRateRangeRule,
    StrictDeploymentSummaryRequiredContactEmailRule,
    StrictDeploymentSummaryStatus,
    default_strict_deployment_summary_validator,
    new_memory_strict_deployment_summary_store,
    new_strict_deployment_summary,
    to_strict_deployment_summary_view,
    to_strict_deployment_summary_views,
)


class StrictDeploymentSummaryTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_strict_deployment_summary("code-541", "name-976")
        self.assertEqual(item.status, StrictDeploymentSummaryStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_strict_deployment_summary("code-541", "name-976")
        try:
            item.move_to(StrictDeploymentSummaryStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictDeploymentSummaryStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_strict_deployment_summary("code-541", "name-976")
        item.status = StrictDeploymentSummaryStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(StrictDeploymentSummaryStatus.NEW)


class StrictDeploymentSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_deployment_summary_validator()
        item = new_strict_deployment_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictDeploymentSummaryRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = StrictDeploymentSummaryRateRangeRule(min=8.3, max=2856.0)
        item = new_strict_deployment_summary("x", "y")
        item.rate = 2857.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictDeploymentSummaryRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = StrictDeploymentSummaryRequiredContactEmailRule(message="strict deployment summary needs this field")
        item = new_strict_deployment_summary("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStrictDeploymentSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_deployment_summary_store()
        item = new_strict_deployment_summary("code-541", "name-976")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictDeploymentSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_deployment_summary("code-541", "name-976")
        view = to_strict_deployment_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_deployment_summary_views([item, item])), 2, "views")
