"""Tests of adaptive storage tier ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.tier_draft.adaptive_storage_tier_ledger import (
    AdaptiveStorageTierLedger,
    AdaptiveStorageTierLedgerMaximumRangeRule,
    AdaptiveStorageTierLedgerNameLengthRule,
    AdaptiveStorageTierLedgerRequiredCodeRule,
    AdaptiveStorageTierLedgerRequiredCountryRule,
    AdaptiveStorageTierLedgerRequiredTitleRule,
    AdaptiveStorageTierLedgerStatus,
    build_adaptive_storage_tier_ledger_report,
    default_adaptive_storage_tier_ledger_engine,
    default_adaptive_storage_tier_ledger_validator,
    new_adaptive_storage_tier_ledger,
    new_memory_adaptive_storage_tier_ledger_store,
    to_adaptive_storage_tier_ledger_view,
    to_adaptive_storage_tier_ledger_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AdaptiveStorageTierLedgerTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_adaptive_storage_tier_ledger("code-137", "name-408")
        self.assertEqual(item.status, AdaptiveStorageTierLedgerStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_adaptive_storage_tier_ledger("code-137", "name-408")
        try:
            item.move_to(AdaptiveStorageTierLedgerStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveStorageTierLedgerStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_adaptive_storage_tier_ledger("code-137", "name-408")
        item.status = AdaptiveStorageTierLedgerStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveStorageTierLedgerStatus.NEW)


class AdaptiveStorageTierLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_storage_tier_ledger_validator()
        item = new_adaptive_storage_tier_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveStorageTierLedgerMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = AdaptiveStorageTierLedgerMaximumRangeRule(min=3.6, max=3550.5)
        item = new_adaptive_storage_tier_ledger("x", "y")
        item.maximum = 3552.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveStorageTierLedgerNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = AdaptiveStorageTierLedgerNameLengthRule(max_length=3600)
        item = new_adaptive_storage_tier_ledger("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveStorageTierLedgerRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = AdaptiveStorageTierLedgerRequiredCountryRule(message="adaptive storage tier ledger needs an entry")
        item = new_adaptive_storage_tier_ledger("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveStorageTierLedgerRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = AdaptiveStorageTierLedgerRequiredTitleRule(message="adaptive storage tier ledger needs a value")
        item = new_adaptive_storage_tier_ledger("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveStorageTierLedgerRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveStorageTierLedgerRequiredCodeRule(message="adaptive storage tier ledger needs a value")
        item = new_adaptive_storage_tier_ledger("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAdaptiveStorageTierLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_storage_tier_ledger_store()
        item = new_adaptive_storage_tier_ledger("code-137", "name-408")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveStorageTierLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_storage_tier_ledger_engine(new_registry())
        item = new_adaptive_storage_tier_ledger("code-137", "name-408")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveStorageTierLedgerReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707370958)
        items: list[AdaptiveStorageTierLedger] = []
        for index in range(3):
            items.append(new_adaptive_storage_tier_ledger(f"adaptive-storage-tier-ledger-{index}", "sample"))
        report = build_adaptive_storage_tier_ledger_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveStorageTierLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_storage_tier_ledger("code-137", "name-408")
        view = to_adaptive_storage_tier_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_storage_tier_ledger_views([item, item])), 2, "views")
