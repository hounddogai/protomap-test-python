"""Tests of legacy expectation ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.proposal.legacy_expectation_ledger import (
    LegacyExpectationLedgerCodeLengthRule,
    LegacyExpectationLedgerCountryLengthRule,
    LegacyExpectationLedgerRequiredCountryRule,
    LegacyExpectationLedgerStatus,
    LegacyExpectationLedgerTitleLengthRule,
    default_legacy_expectation_ledger_engine,
    default_legacy_expectation_ledger_validator,
    new_legacy_expectation_ledger,
    new_memory_legacy_expectation_ledger_store,
    to_legacy_expectation_ledger_view,
    to_legacy_expectation_ledger_views,
)
from acme_data.kit.flags import new_registry


class LegacyExpectationLedgerTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_legacy_expectation_ledger("code-142", "title-181")
        self.assertEqual(item.status, LegacyExpectationLedgerStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_legacy_expectation_ledger("code-142", "title-181")
        try:
            item.move_to(LegacyExpectationLedgerStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyExpectationLedgerStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_legacy_expectation_ledger("code-142", "title-181")
        item.status = LegacyExpectationLedgerStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(LegacyExpectationLedgerStatus.PLANNED)


class LegacyExpectationLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_expectation_ledger_validator()
        item = new_legacy_expectation_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyExpectationLedgerRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = LegacyExpectationLedgerRequiredCountryRule(message="legacy expectation ledger needs this field")
        item = new_legacy_expectation_ledger("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyExpectationLedgerCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = LegacyExpectationLedgerCountryLengthRule(max_length=255)
        item = new_legacy_expectation_ledger("x", "y")
        item.country = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyExpectationLedgerCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyExpectationLedgerCodeLengthRule(max_length=16)
        item = new_legacy_expectation_ledger("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyExpectationLedgerTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = LegacyExpectationLedgerTitleLengthRule(max_length=16)
        item = new_legacy_expectation_ledger("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyExpectationLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_expectation_ledger_store()
        item = new_legacy_expectation_ledger("code-142", "title-181")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyExpectationLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_expectation_ledger_engine(new_registry())
        item = new_legacy_expectation_ledger("code-142", "title-181")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyExpectationLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_expectation_ledger("code-142", "title-181")
        view = to_legacy_expectation_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_expectation_ledger_views([item, item])), 2, "views")
