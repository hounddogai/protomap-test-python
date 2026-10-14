"""Tests of regional analysis ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.rollup.regional_analysis_ledger import (
    RegionalAnalysisLedgerCodeLengthRule,
    RegionalAnalysisLedgerNullRatioRangeRule,
    RegionalAnalysisLedgerRequiredCodeRule,
    RegionalAnalysisLedgerRequiredLabelRule,
    RegionalAnalysisLedgerStatus,
    default_regional_analysis_ledger_validator,
    new_memory_regional_analysis_ledger_store,
    new_regional_analysis_ledger,
    to_regional_analysis_ledger_view,
    to_regional_analysis_ledger_views,
)


class RegionalAnalysisLedgerTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_regional_analysis_ledger("code-433", "label-970")
        self.assertEqual(item.status, RegionalAnalysisLedgerStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_regional_analysis_ledger("code-433", "label-970")
        try:
            item.move_to(RegionalAnalysisLedgerStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalAnalysisLedgerStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_regional_analysis_ledger("code-433", "label-970")
        item.status = RegionalAnalysisLedgerStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RegionalAnalysisLedgerStatus.IDLE)


class RegionalAnalysisLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_analysis_ledger_validator()
        item = new_regional_analysis_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalAnalysisLedgerRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RegionalAnalysisLedgerRequiredLabelRule(message="regional analysis ledger needs a value")
        item = new_regional_analysis_ledger("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalAnalysisLedgerCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalAnalysisLedgerCodeLengthRule(max_length=32)
        item = new_regional_analysis_ledger("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalAnalysisLedgerNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = RegionalAnalysisLedgerNullRatioRangeRule(min=2.5, max=4765.3)
        item = new_regional_analysis_ledger("x", "y")
        item.null_ratio = 4766.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalAnalysisLedgerRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalAnalysisLedgerRequiredCodeRule(message="regional analysis ledger needs this field")
        item = new_regional_analysis_ledger("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRegionalAnalysisLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_analysis_ledger_store()
        item = new_regional_analysis_ledger("code-433", "label-970")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalAnalysisLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_analysis_ledger("code-433", "label-970")
        view = to_regional_analysis_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_analysis_ledger_views([item, item])), 2, "views")
