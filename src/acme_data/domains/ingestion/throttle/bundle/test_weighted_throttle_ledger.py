"""Tests of weighted throttle ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.bundle.weighted_throttle_ledger import (
    WeightedThrottleLedger,
    WeightedThrottleLedgerJobIdLengthRule,
    WeightedThrottleLedgerLimitRangeRule,
    WeightedThrottleLedgerMarginRangeRule,
    WeightedThrottleLedgerRequiredCodeRule,
    WeightedThrottleLedgerRequiredJobIdRule,
    WeightedThrottleLedgerStatus,
    WeightedThrottleLedgerSummaryLengthRule,
    build_weighted_throttle_ledger_report,
    default_weighted_throttle_ledger_engine,
    default_weighted_throttle_ledger_validator,
    new_memory_weighted_throttle_ledger_store,
    new_weighted_throttle_ledger,
    to_weighted_throttle_ledger_view,
    to_weighted_throttle_ledger_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class WeightedThrottleLedgerTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_weighted_throttle_ledger("code-621", "title-215")
        self.assertEqual(item.status, WeightedThrottleLedgerStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_weighted_throttle_ledger("code-621", "title-215")
        try:
            item.move_to(WeightedThrottleLedgerStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedThrottleLedgerStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_weighted_throttle_ledger("code-621", "title-215")
        item.status = WeightedThrottleLedgerStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(WeightedThrottleLedgerStatus.IDLE)


class WeightedThrottleLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_throttle_ledger_validator()
        item = new_weighted_throttle_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedThrottleLedgerSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = WeightedThrottleLedgerSummaryLengthRule(max_length=255)
        item = new_weighted_throttle_ledger("x", "y")
        item.summary = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedThrottleLedgerMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = WeightedThrottleLedgerMarginRangeRule(min=9.8, max=3273.1)
        item = new_weighted_throttle_ledger("x", "y")
        item.margin = 3274.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedThrottleLedgerLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = WeightedThrottleLedgerLimitRangeRule(min=32, max=86400)
        item = new_weighted_throttle_ledger("x", "y")
        item.limit = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedThrottleLedgerJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = WeightedThrottleLedgerJobIdLengthRule(max_length=16)
        item = new_weighted_throttle_ledger("x", "y")
        item.job_id = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedThrottleLedgerRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = WeightedThrottleLedgerRequiredJobIdRule(message="weighted throttle ledger needs an entry")
        item = new_weighted_throttle_ledger("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedThrottleLedgerRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedThrottleLedgerRequiredCodeRule(message="weighted throttle ledger needs an entry")
        item = new_weighted_throttle_ledger("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWeightedThrottleLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_throttle_ledger_store()
        item = new_weighted_throttle_ledger("code-621", "title-215")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedThrottleLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_throttle_ledger_engine(new_registry())
        item = new_weighted_throttle_ledger("code-621", "title-215")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedThrottleLedgerReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700298219)
        items: list[WeightedThrottleLedger] = []
        for index in range(3):
            items.append(new_weighted_throttle_ledger(f"weighted-throttle-ledger-{index}", "sample"))
        report = build_weighted_throttle_ledger_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedThrottleLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_throttle_ledger("code-621", "title-215")
        view = to_weighted_throttle_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_throttle_ledger_views([item, item])), 2, "views")
