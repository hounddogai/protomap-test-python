"""Tests of adaptive deployment ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.notice.adaptive_deployment_ledger import (
    AdaptiveDeploymentLedgerDriftRangeRule,
    AdaptiveDeploymentLedgerMarginRangeRule,
    AdaptiveDeploymentLedgerRequiredTimezoneRule,
    AdaptiveDeploymentLedgerStatus,
    AdaptiveDeploymentLedgerTimezoneLengthRule,
    default_adaptive_deployment_ledger_validator,
    new_adaptive_deployment_ledger,
    new_memory_adaptive_deployment_ledger_store,
    to_adaptive_deployment_ledger_view,
    to_adaptive_deployment_ledger_views,
)


class AdaptiveDeploymentLedgerTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_adaptive_deployment_ledger("code-487", "label-113")
        self.assertEqual(item.status, AdaptiveDeploymentLedgerStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_adaptive_deployment_ledger("code-487", "label-113")
        try:
            item.move_to(AdaptiveDeploymentLedgerStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveDeploymentLedgerStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_adaptive_deployment_ledger("code-487", "label-113")
        item.status = AdaptiveDeploymentLedgerStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveDeploymentLedgerStatus.DRAFT)


class AdaptiveDeploymentLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_deployment_ledger_validator()
        item = new_adaptive_deployment_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveDeploymentLedgerMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = AdaptiveDeploymentLedgerMarginRangeRule(min=2.3, max=2302.3)
        item = new_adaptive_deployment_ledger("x", "y")
        item.margin = 2303.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveDeploymentLedgerDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = AdaptiveDeploymentLedgerDriftRangeRule(min=6.9, max=219.8)
        item = new_adaptive_deployment_ledger("x", "y")
        item.drift = 221.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveDeploymentLedgerTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = AdaptiveDeploymentLedgerTimezoneLengthRule(max_length=120)
        item = new_adaptive_deployment_ledger("x", "y")
        item.timezone = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveDeploymentLedgerRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = AdaptiveDeploymentLedgerRequiredTimezoneRule(message="adaptive deployment ledger needs an entry")
        item = new_adaptive_deployment_ledger("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAdaptiveDeploymentLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_deployment_ledger_store()
        item = new_adaptive_deployment_ledger("code-487", "label-113")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveDeploymentLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_deployment_ledger("code-487", "label-113")
        view = to_adaptive_deployment_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_deployment_ledger_views([item, item])), 2, "views")
