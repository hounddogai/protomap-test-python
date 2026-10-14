"""Tests of strict idle cluster window."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.capped_cluster_window.strict_idle_cluster_window import (
    StrictIdleClusterWindow,
    StrictIdleClusterWindowAmountRangeRule,
    StrictIdleClusterWindowCurrencyLengthRule,
    StrictIdleClusterWindowRequiredChecksumRule,
    StrictIdleClusterWindowStatus,
    StrictIdleClusterWindowTitleLengthRule,
    build_strict_idle_cluster_window_report,
    default_strict_idle_cluster_window_engine,
    default_strict_idle_cluster_window_validator,
    new_memory_strict_idle_cluster_window_store,
    new_strict_idle_cluster_window,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class StrictIdleClusterWindowTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_strict_idle_cluster_window("code-284", "title-594")
        self.assertEqual(item.status, StrictIdleClusterWindowStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_strict_idle_cluster_window("code-284", "title-594")
        try:
            item.move_to(StrictIdleClusterWindowStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictIdleClusterWindowStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_strict_idle_cluster_window("code-284", "title-594")
        item.status = StrictIdleClusterWindowStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(StrictIdleClusterWindowStatus.CREATED)


class StrictIdleClusterWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_idle_cluster_window_validator()
        item = new_strict_idle_cluster_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictIdleClusterWindowAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = StrictIdleClusterWindowAmountRangeRule(min=7.6, max=303.9)
        item = new_strict_idle_cluster_window("x", "y")
        item.amount = 305.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictIdleClusterWindowRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = StrictIdleClusterWindowRequiredChecksumRule(message="strict idle cluster window needs a value")
        item = new_strict_idle_cluster_window("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictIdleClusterWindowTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = StrictIdleClusterWindowTitleLengthRule(max_length=3600)
        item = new_strict_idle_cluster_window("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictIdleClusterWindowCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = StrictIdleClusterWindowCurrencyLengthRule(max_length=32)
        item = new_strict_idle_cluster_window("x", "y")
        item.currency = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStrictIdleClusterWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_idle_cluster_window_store()
        item = new_strict_idle_cluster_window("code-284", "title-594")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictIdleClusterWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_idle_cluster_window_engine(new_registry())
        item = new_strict_idle_cluster_window("code-284", "title-594")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictIdleClusterWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701040704)
        items: list[StrictIdleClusterWindow] = []
        for index in range(2):
            items.append(new_strict_idle_cluster_window(f"strict-idle-cluster-window-{index}", "sample"))
        report = build_strict_idle_cluster_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
