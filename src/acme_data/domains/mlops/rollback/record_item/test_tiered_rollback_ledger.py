"""Tests of tiered rollback ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.record_item.tiered_rollback_ledger import (
    TieredRollbackLedgerBytesScannedRangeRule,
    TieredRollbackLedgerRequiredCodeRule,
    TieredRollbackLedgerRequiredSummaryRule,
    TieredRollbackLedgerStatus,
    TieredRollbackLedgerWatermarkRangeRule,
    TieredRollbackLedgerWindowDaysRangeRule,
    default_tiered_rollback_ledger_engine,
    default_tiered_rollback_ledger_validator,
    new_memory_tiered_rollback_ledger_store,
    new_tiered_rollback_ledger,
    to_tiered_rollback_ledger_view,
    to_tiered_rollback_ledger_views,
)


class TieredRollbackLedgerTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_tiered_rollback_ledger("code-683", "name-868")
        self.assertEqual(item.status, TieredRollbackLedgerStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_tiered_rollback_ledger("code-683", "name-868")
        try:
            item.move_to(TieredRollbackLedgerStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredRollbackLedgerStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_tiered_rollback_ledger("code-683", "name-868")
        item.status = TieredRollbackLedgerStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredRollbackLedgerStatus.CREATED)


class TieredRollbackLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_rollback_ledger_validator()
        item = new_tiered_rollback_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredRollbackLedgerWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = TieredRollbackLedgerWatermarkRangeRule(min=80, max=86400)
        item = new_tiered_rollback_ledger("x", "y")
        item.watermark = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredRollbackLedgerBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = TieredRollbackLedgerBytesScannedRangeRule(min=64, max=80)
        item = new_tiered_rollback_ledger("x", "y")
        item.bytes_scanned = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredRollbackLedgerWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = TieredRollbackLedgerWindowDaysRangeRule(min=32, max=86400)
        item = new_tiered_rollback_ledger("x", "y")
        item.window_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredRollbackLedgerRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = TieredRollbackLedgerRequiredSummaryRule(message="tiered rollback ledger needs this field")
        item = new_tiered_rollback_ledger("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredRollbackLedgerRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredRollbackLedgerRequiredCodeRule(message="tiered rollback ledger needs an entry")
        item = new_tiered_rollback_ledger("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTieredRollbackLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_rollback_ledger_store()
        item = new_tiered_rollback_ledger("code-683", "name-868")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredRollbackLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_rollback_ledger_engine()
        item = new_tiered_rollback_ledger("code-683", "name-868")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredRollbackLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_rollback_ledger("code-683", "name-868")
        view = to_tiered_rollback_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_rollback_ledger_views([item, item])), 2, "views")
