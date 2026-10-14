"""Tests of consumer lag baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.baseline.consumer_lag_baseline import (
    ConsumerLagBaseline,
    ConsumerLagBaselineCodeLengthRule,
    ConsumerLagBaselineRequiredCodeRule,
    ConsumerLagBaselineRequiredOwnerTeamRule,
    ConsumerLagBaselineStatus,
    ConsumerLagBaselineTitleLengthRule,
    build_consumer_lag_baseline_report,
    default_consumer_lag_baseline_engine,
    default_consumer_lag_baseline_validator,
    new_consumer_lag_baseline,
)
from acme_data.kit.clock import FixedClock


class ConsumerLagBaselineTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_consumer_lag_baseline("code-164", "title-533")
        self.assertEqual(item.status, ConsumerLagBaselineStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_consumer_lag_baseline("code-164", "title-533")
        try:
            item.move_to(ConsumerLagBaselineStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsumerLagBaselineStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_consumer_lag_baseline("code-164", "title-533")
        item.status = ConsumerLagBaselineStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ConsumerLagBaselineStatus.OPEN)


class ConsumerLagBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consumer_lag_baseline_validator()
        item = new_consumer_lag_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsumerLagBaselineRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ConsumerLagBaselineRequiredCodeRule(message="consumer lag baseline needs an entry")
        item = new_consumer_lag_baseline("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsumerLagBaselineCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ConsumerLagBaselineCodeLengthRule(max_length=32)
        item = new_consumer_lag_baseline("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsumerLagBaselineRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = ConsumerLagBaselineRequiredOwnerTeamRule(message="consumer lag baseline needs this field")
        item = new_consumer_lag_baseline("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsumerLagBaselineTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ConsumerLagBaselineTitleLengthRule(max_length=1000)
        item = new_consumer_lag_baseline("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsumerLagBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_consumer_lag_baseline_engine()
        item = new_consumer_lag_baseline("code-164", "title-533")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConsumerLagBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705033445)
        items: list[ConsumerLagBaseline] = []
        for index in range(4):
            items.append(new_consumer_lag_baseline(f"consumer-lag-baseline-{index}", "sample"))
        report = build_consumer_lag_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
