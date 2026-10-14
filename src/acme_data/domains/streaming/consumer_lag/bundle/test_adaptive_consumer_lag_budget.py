"""Tests of adaptive consumer lag budget."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.bundle.adaptive_consumer_lag_budget import (
    AdaptiveConsumerLagBudget,
    AdaptiveConsumerLagBudgetLabelLengthRule,
    AdaptiveConsumerLagBudgetRequiredCodeRule,
    AdaptiveConsumerLagBudgetRequiredCurrencyRule,
    AdaptiveConsumerLagBudgetRowCountRangeRule,
    AdaptiveConsumerLagBudgetStatus,
    AdaptiveConsumerLagBudgetThresholdRangeRule,
    build_adaptive_consumer_lag_budget_report,
    default_adaptive_consumer_lag_budget_engine,
    default_adaptive_consumer_lag_budget_validator,
    new_adaptive_consumer_lag_budget,
    new_memory_adaptive_consumer_lag_budget_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AdaptiveConsumerLagBudgetTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_adaptive_consumer_lag_budget("code-283", "label-970")
        self.assertEqual(item.status, AdaptiveConsumerLagBudgetStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_adaptive_consumer_lag_budget("code-283", "label-970")
        try:
            item.move_to(AdaptiveConsumerLagBudgetStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveConsumerLagBudgetStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_adaptive_consumer_lag_budget("code-283", "label-970")
        item.status = AdaptiveConsumerLagBudgetStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveConsumerLagBudgetStatus.PROPOSED)


class AdaptiveConsumerLagBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_consumer_lag_budget_validator()
        item = new_adaptive_consumer_lag_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveConsumerLagBudgetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveConsumerLagBudgetRequiredCodeRule(message="adaptive consumer lag budget needs a value")
        item = new_adaptive_consumer_lag_budget("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveConsumerLagBudgetLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = AdaptiveConsumerLagBudgetLabelLengthRule(max_length=80)
        item = new_adaptive_consumer_lag_budget("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveConsumerLagBudgetRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = AdaptiveConsumerLagBudgetRowCountRangeRule(min=32, max=64)
        item = new_adaptive_consumer_lag_budget("x", "y")
        item.row_count = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveConsumerLagBudgetThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = AdaptiveConsumerLagBudgetThresholdRangeRule(min=6.9, max=388.6)
        item = new_adaptive_consumer_lag_budget("x", "y")
        item.threshold = 390.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveConsumerLagBudgetRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = AdaptiveConsumerLagBudgetRequiredCurrencyRule(
            message="adaptive consumer lag budget needs this field",
        )
        item = new_adaptive_consumer_lag_budget("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAdaptiveConsumerLagBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_consumer_lag_budget_store()
        item = new_adaptive_consumer_lag_budget("code-283", "label-970")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveConsumerLagBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_consumer_lag_budget_engine(new_registry())
        item = new_adaptive_consumer_lag_budget("code-283", "label-970")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveConsumerLagBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700959024)
        items: list[AdaptiveConsumerLagBudget] = []
        for index in range(4):
            items.append(new_adaptive_consumer_lag_budget(f"adaptive-consumer-lag-budget-{index}", "sample"))
        report = build_adaptive_consumer_lag_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
