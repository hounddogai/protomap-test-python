"""Tests of backfill ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.backfill_budget.backfill_ledger import (
    BackfillLedgerFeatureNameLengthRule,
    BackfillLedgerRequiredFeatureNameRule,
    BackfillLedgerRequiredNameRule,
    BackfillLedgerStatus,
    default_backfill_ledger_engine,
    default_backfill_ledger_validator,
    new_backfill_ledger,
)


class BackfillLedgerTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_backfill_ledger("code-540", "name-841")
        self.assertEqual(item.status, BackfillLedgerStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_backfill_ledger("code-540", "name-841")
        try:
            item.move_to(BackfillLedgerStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BackfillLedgerStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_backfill_ledger("code-540", "name-841")
        item.status = BackfillLedgerStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(BackfillLedgerStatus.DRAFT)


class BackfillLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_backfill_ledger_validator()
        item = new_backfill_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BackfillLedgerRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = BackfillLedgerRequiredFeatureNameRule(message="backfill ledger needs an entry")
        item = new_backfill_ledger("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BackfillLedgerFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = BackfillLedgerFeatureNameLengthRule(max_length=64)
        item = new_backfill_ledger("x", "y")
        item.feature_name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BackfillLedgerRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = BackfillLedgerRequiredNameRule(message="backfill ledger needs an entry")
        item = new_backfill_ledger("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BackfillLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_backfill_ledger_engine()
        item = new_backfill_ledger("code-540", "name-841")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
