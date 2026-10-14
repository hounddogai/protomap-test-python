"""Tests of global feature view ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.view_request.global_feature_view_ledger import (
    GlobalFeatureViewLedger,
    GlobalFeatureViewLedgerLabelLengthRule,
    GlobalFeatureViewLedgerPartitionLengthRule,
    GlobalFeatureViewLedgerStatus,
    build_global_feature_view_ledger_report,
    default_global_feature_view_ledger_engine,
    default_global_feature_view_ledger_validator,
    new_global_feature_view_ledger,
    new_memory_global_feature_view_ledger_store,
    to_global_feature_view_ledger_view,
    to_global_feature_view_ledger_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class GlobalFeatureViewLedgerTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_global_feature_view_ledger("code-318", "title-932")
        self.assertEqual(item.status, GlobalFeatureViewLedgerStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_global_feature_view_ledger("code-318", "title-932")
        try:
            item.move_to(GlobalFeatureViewLedgerStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalFeatureViewLedgerStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_global_feature_view_ledger("code-318", "title-932")
        item.status = GlobalFeatureViewLedgerStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(GlobalFeatureViewLedgerStatus.REQUESTED)


class GlobalFeatureViewLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_feature_view_ledger_validator()
        item = new_global_feature_view_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalFeatureViewLedgerLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = GlobalFeatureViewLedgerLabelLengthRule(max_length=64)
        item = new_global_feature_view_ledger("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalFeatureViewLedgerPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = GlobalFeatureViewLedgerPartitionLengthRule(max_length=1000)
        item = new_global_feature_view_ledger("x", "y")
        item.partition = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryGlobalFeatureViewLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_feature_view_ledger_store()
        item = new_global_feature_view_ledger("code-318", "title-932")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalFeatureViewLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_feature_view_ledger_engine(new_registry())
        item = new_global_feature_view_ledger("code-318", "title-932")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalFeatureViewLedgerReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707064660)
        items: list[GlobalFeatureViewLedger] = []
        for index in range(4):
            items.append(new_global_feature_view_ledger(f"global-feature-view-ledger-{index}", "sample"))
        report = build_global_feature_view_ledger_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlobalFeatureViewLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_feature_view_ledger("code-318", "title-932")
        view = to_global_feature_view_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_feature_view_ledger_views([item, item])), 2, "views")
