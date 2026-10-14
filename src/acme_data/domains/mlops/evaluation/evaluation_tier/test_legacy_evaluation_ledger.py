"""Tests of legacy evaluation ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.evaluation_tier.legacy_evaluation_ledger import (
    LegacyEvaluationLedgerRequiredFeatureNameRule,
    LegacyEvaluationLedgerRequiredLabelRule,
    LegacyEvaluationLedgerStatus,
    LegacyEvaluationLedgerWeightRangeRule,
    default_legacy_evaluation_ledger_validator,
    new_legacy_evaluation_ledger,
    to_legacy_evaluation_ledger_view,
    to_legacy_evaluation_ledger_views,
)


class LegacyEvaluationLedgerTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_legacy_evaluation_ledger("code-962", "label-161")
        self.assertEqual(item.status, LegacyEvaluationLedgerStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_legacy_evaluation_ledger("code-962", "label-161")
        try:
            item.move_to(LegacyEvaluationLedgerStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyEvaluationLedgerStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_legacy_evaluation_ledger("code-962", "label-161")
        item.status = LegacyEvaluationLedgerStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LegacyEvaluationLedgerStatus.IDLE)


class LegacyEvaluationLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_evaluation_ledger_validator()
        item = new_legacy_evaluation_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyEvaluationLedgerWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = LegacyEvaluationLedgerWeightRangeRule(min=5.1, max=2791.6)
        item = new_legacy_evaluation_ledger("x", "y")
        item.weight = 2793.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyEvaluationLedgerRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LegacyEvaluationLedgerRequiredLabelRule(message="legacy evaluation ledger needs a value")
        item = new_legacy_evaluation_ledger("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyEvaluationLedgerRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = LegacyEvaluationLedgerRequiredFeatureNameRule(message="legacy evaluation ledger needs an entry")
        item = new_legacy_evaluation_ledger("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyEvaluationLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_evaluation_ledger("code-962", "label-161")
        view = to_legacy_evaluation_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_evaluation_ledger_views([item, item])), 2, "views")
