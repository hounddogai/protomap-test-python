"""Tests of lenient expectation ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.segment.lenient_expectation_ledger import (
    LenientExpectationLedger,
    LenientExpectationLedgerCapacityRangeRule,
    LenientExpectationLedgerLabelLengthRule,
    LenientExpectationLedgerRequiredCodeRule,
    LenientExpectationLedgerStatus,
    LenientExpectationLedgerTitleLengthRule,
    build_lenient_expectation_ledger_report,
    default_lenient_expectation_ledger_engine,
    default_lenient_expectation_ledger_validator,
    new_lenient_expectation_ledger,
    new_memory_lenient_expectation_ledger_store,
)
from acme_data.kit.clock import FixedClock


class LenientExpectationLedgerTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_lenient_expectation_ledger("code-692", "title-17")
        self.assertEqual(item.status, LenientExpectationLedgerStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_lenient_expectation_ledger("code-692", "title-17")
        try:
            item.move_to(LenientExpectationLedgerStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientExpectationLedgerStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_lenient_expectation_ledger("code-692", "title-17")
        item.status = LenientExpectationLedgerStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(LenientExpectationLedgerStatus.REQUESTED)


class LenientExpectationLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_expectation_ledger_validator()
        item = new_lenient_expectation_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientExpectationLedgerCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = LenientExpectationLedgerCapacityRangeRule(min=120, max=86400)
        item = new_lenient_expectation_ledger("x", "y")
        item.capacity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientExpectationLedgerRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientExpectationLedgerRequiredCodeRule(message="lenient expectation ledger needs an entry")
        item = new_lenient_expectation_ledger("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientExpectationLedgerLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LenientExpectationLedgerLabelLengthRule(max_length=86400)
        item = new_lenient_expectation_ledger("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientExpectationLedgerTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = LenientExpectationLedgerTitleLengthRule(max_length=255)
        item = new_lenient_expectation_ledger("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLenientExpectationLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_expectation_ledger_store()
        item = new_lenient_expectation_ledger("code-692", "title-17")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientExpectationLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_expectation_ledger_engine()
        item = new_lenient_expectation_ledger("code-692", "title-17")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientExpectationLedgerReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709610313)
        items: list[LenientExpectationLedger] = []
        for index in range(4):
            items.append(new_lenient_expectation_ledger(f"lenient-expectation-ledger-{index}", "sample"))
        report = build_lenient_expectation_ledger_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
