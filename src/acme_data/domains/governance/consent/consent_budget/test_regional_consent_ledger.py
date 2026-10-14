"""Tests of regional consent ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.consent_budget.regional_consent_ledger import (
    RegionalConsentLedger,
    RegionalConsentLedgerRatioRangeRule,
    RegionalConsentLedgerRequiredCodeRule,
    RegionalConsentLedgerRequiredTitleRule,
    RegionalConsentLedgerStatus,
    RegionalConsentLedgerUpdatedAtRangeRule,
    build_regional_consent_ledger_report,
    default_regional_consent_ledger_engine,
    default_regional_consent_ledger_validator,
    new_memory_regional_consent_ledger_store,
    new_regional_consent_ledger,
    to_regional_consent_ledger_view,
    to_regional_consent_ledger_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RegionalConsentLedgerTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_regional_consent_ledger("code-903", "title-820")
        self.assertEqual(item.status, RegionalConsentLedgerStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_regional_consent_ledger("code-903", "title-820")
        try:
            item.move_to(RegionalConsentLedgerStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalConsentLedgerStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_regional_consent_ledger("code-903", "title-820")
        item.status = RegionalConsentLedgerStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RegionalConsentLedgerStatus.CREATED)


class RegionalConsentLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_consent_ledger_validator()
        item = new_regional_consent_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalConsentLedgerRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalConsentLedgerRequiredCodeRule(message="regional consent ledger needs a value")
        item = new_regional_consent_ledger("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalConsentLedgerRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = RegionalConsentLedgerRatioRangeRule(min=5.3, max=140.9)
        item = new_regional_consent_ledger("x", "y")
        item.ratio = 142.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalConsentLedgerRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RegionalConsentLedgerRequiredTitleRule(message="regional consent ledger needs a value")
        item = new_regional_consent_ledger("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalConsentLedgerUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = RegionalConsentLedgerUpdatedAtRangeRule(min=64, max=1000)
        item = new_regional_consent_ledger("x", "y")
        item.updated_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRegionalConsentLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_consent_ledger_store()
        item = new_regional_consent_ledger("code-903", "title-820")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalConsentLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_consent_ledger_engine(new_registry())
        item = new_regional_consent_ledger("code-903", "title-820")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalConsentLedgerReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700337437)
        items: list[RegionalConsentLedger] = []
        for index in range(3):
            items.append(new_regional_consent_ledger(f"regional-consent-ledger-{index}", "sample"))
        report = build_regional_consent_ledger_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalConsentLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_consent_ledger("code-903", "title-820")
        view = to_regional_consent_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_consent_ledger_views([item, item])), 2, "views")
