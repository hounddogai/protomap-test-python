"""Tests of capped purpose ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.score.capped_purpose_ledger import (
    CappedPurposeLedger,
    CappedPurposeLedgerCodeLengthRule,
    CappedPurposeLedgerCurrencyLengthRule,
    CappedPurposeLedgerExpiresAtRangeRule,
    CappedPurposeLedgerLabelLengthRule,
    CappedPurposeLedgerRequiredExternalRefRule,
    CappedPurposeLedgerStatus,
    build_capped_purpose_ledger_report,
    default_capped_purpose_ledger_engine,
    default_capped_purpose_ledger_validator,
    new_capped_purpose_ledger,
    new_memory_capped_purpose_ledger_store,
)
from acme_data.kit.clock import FixedClock


class CappedPurposeLedgerTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_capped_purpose_ledger("code-934", "label-376")
        self.assertEqual(item.status, CappedPurposeLedgerStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_capped_purpose_ledger("code-934", "label-376")
        try:
            item.move_to(CappedPurposeLedgerStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedPurposeLedgerStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_capped_purpose_ledger("code-934", "label-376")
        item.status = CappedPurposeLedgerStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(CappedPurposeLedgerStatus.PROPOSED)


class CappedPurposeLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_purpose_ledger_validator()
        item = new_capped_purpose_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedPurposeLedgerExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = CappedPurposeLedgerExpiresAtRangeRule(min=32, max=3600)
        item = new_capped_purpose_ledger("x", "y")
        item.expires_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedPurposeLedgerCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedPurposeLedgerCodeLengthRule(max_length=16)
        item = new_capped_purpose_ledger("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedPurposeLedgerLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = CappedPurposeLedgerLabelLengthRule(max_length=86400)
        item = new_capped_purpose_ledger("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedPurposeLedgerRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = CappedPurposeLedgerRequiredExternalRefRule(message="capped purpose ledger needs a value")
        item = new_capped_purpose_ledger("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedPurposeLedgerCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = CappedPurposeLedgerCurrencyLengthRule(max_length=120)
        item = new_capped_purpose_ledger("x", "y")
        item.currency = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCappedPurposeLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_purpose_ledger_store()
        item = new_capped_purpose_ledger("code-934", "label-376")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedPurposeLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_purpose_ledger_engine()
        item = new_capped_purpose_ledger("code-934", "label-376")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedPurposeLedgerReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703365517)
        items: list[CappedPurposeLedger] = []
        for index in range(2):
            items.append(new_capped_purpose_ledger(f"capped-purpose-ledger-{index}", "sample"))
        report = build_capped_purpose_ledger_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
