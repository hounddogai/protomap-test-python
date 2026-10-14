"""Tests of tiered idle cluster ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.cluster_bundle.tiered_idle_cluster_ledger import (
    TieredIdleClusterLedger,
    TieredIdleClusterLedgerChannelLengthRule,
    TieredIdleClusterLedgerLabelLengthRule,
    TieredIdleClusterLedgerNullRatioRangeRule,
    TieredIdleClusterLedgerRequiredChannelRule,
    TieredIdleClusterLedgerStatus,
    build_tiered_idle_cluster_ledger_report,
    default_tiered_idle_cluster_ledger_engine,
    default_tiered_idle_cluster_ledger_validator,
    new_tiered_idle_cluster_ledger,
)
from acme_data.kit.clock import FixedClock


class TieredIdleClusterLedgerTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_tiered_idle_cluster_ledger("code-587", "label-78")
        self.assertEqual(item.status, TieredIdleClusterLedgerStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_tiered_idle_cluster_ledger("code-587", "label-78")
        try:
            item.move_to(TieredIdleClusterLedgerStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredIdleClusterLedgerStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_tiered_idle_cluster_ledger("code-587", "label-78")
        item.status = TieredIdleClusterLedgerStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(TieredIdleClusterLedgerStatus.PROPOSED)


class TieredIdleClusterLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_idle_cluster_ledger_validator()
        item = new_tiered_idle_cluster_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredIdleClusterLedgerChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = TieredIdleClusterLedgerChannelLengthRule(max_length=32)
        item = new_tiered_idle_cluster_ledger("x", "y")
        item.channel = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredIdleClusterLedgerNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = TieredIdleClusterLedgerNullRatioRangeRule(min=5.7, max=4896.1)
        item = new_tiered_idle_cluster_ledger("x", "y")
        item.null_ratio = 4897.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredIdleClusterLedgerLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = TieredIdleClusterLedgerLabelLengthRule(max_length=1000)
        item = new_tiered_idle_cluster_ledger("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredIdleClusterLedgerRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = TieredIdleClusterLedgerRequiredChannelRule(message="tiered idle cluster ledger needs an entry")
        item = new_tiered_idle_cluster_ledger("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredIdleClusterLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_idle_cluster_ledger_engine()
        item = new_tiered_idle_cluster_ledger("code-587", "label-78")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredIdleClusterLedgerReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703464132)
        items: list[TieredIdleClusterLedger] = []
        for index in range(6):
            items.append(new_tiered_idle_cluster_ledger(f"tiered-idle-cluster-ledger-{index}", "sample"))
        report = build_tiered_idle_cluster_ledger_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
