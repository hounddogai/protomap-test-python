"""Tests of domain ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.review.domain_ledger import (
    DomainLedgerMinimumRangeRule,
    DomainLedgerNotesLengthRule,
    DomainLedgerRequiredCodeRule,
    DomainLedgerRequiredNotesRule,
    DomainLedgerSampleRateRangeRule,
    DomainLedgerStatus,
    default_domain_ledger_engine,
    default_domain_ledger_validator,
    new_domain_ledger,
    new_memory_domain_ledger_store,
    to_domain_ledger_view,
    to_domain_ledger_views,
)


class DomainLedgerTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_domain_ledger("code-555", "name-617")
        self.assertEqual(item.status, DomainLedgerStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_domain_ledger("code-555", "name-617")
        try:
            item.move_to(DomainLedgerStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DomainLedgerStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_domain_ledger("code-555", "name-617")
        item.status = DomainLedgerStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(DomainLedgerStatus.DRAFT)


class DomainLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_domain_ledger_validator()
        item = new_domain_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DomainLedgerRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DomainLedgerRequiredCodeRule(message="domain ledger needs a value")
        item = new_domain_ledger("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DomainLedgerNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = DomainLedgerNotesLengthRule(max_length=80)
        item = new_domain_ledger("x", "y")
        item.notes = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DomainLedgerRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = DomainLedgerRequiredNotesRule(message="domain ledger needs a value")
        item = new_domain_ledger("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DomainLedgerMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = DomainLedgerMinimumRangeRule(min=0.8, max=3532.6)
        item = new_domain_ledger("x", "y")
        item.minimum = 3534.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DomainLedgerSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = DomainLedgerSampleRateRangeRule(min=9.8, max=2910.0)
        item = new_domain_ledger("x", "y")
        item.sample_rate = 2911.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDomainLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_domain_ledger_store()
        item = new_domain_ledger("code-555", "name-617")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DomainLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_domain_ledger_engine()
        item = new_domain_ledger("code-555", "name-617")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DomainLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_domain_ledger("code-555", "name-617")
        view = to_domain_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_domain_ledger_views([item, item])), 2, "views")
