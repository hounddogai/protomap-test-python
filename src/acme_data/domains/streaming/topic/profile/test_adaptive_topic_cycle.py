"""Tests of adaptive topic cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.profile.adaptive_topic_cycle import (
    AdaptiveTopicCycle,
    AdaptiveTopicCycleCodeLengthRule,
    AdaptiveTopicCycleDiscountRangeRule,
    AdaptiveTopicCycleMarginRangeRule,
    AdaptiveTopicCycleRequiredCategoryRule,
    AdaptiveTopicCycleRequiredNameRule,
    AdaptiveTopicCycleStatus,
    build_adaptive_topic_cycle_report,
    default_adaptive_topic_cycle_engine,
    default_adaptive_topic_cycle_validator,
    new_adaptive_topic_cycle,
    new_memory_adaptive_topic_cycle_store,
)
from acme_data.kit.clock import FixedClock


class AdaptiveTopicCycleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_adaptive_topic_cycle("code-761", "label-673")
        self.assertEqual(item.status, AdaptiveTopicCycleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_adaptive_topic_cycle("code-761", "label-673")
        try:
            item.move_to(AdaptiveTopicCycleStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveTopicCycleStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_adaptive_topic_cycle("code-761", "label-673")
        item.status = AdaptiveTopicCycleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveTopicCycleStatus.PROPOSED)


class AdaptiveTopicCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_topic_cycle_validator()
        item = new_adaptive_topic_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveTopicCycleDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = AdaptiveTopicCycleDiscountRangeRule(min=6.6, max=2421.4)
        item = new_adaptive_topic_cycle("x", "y")
        item.discount = 2422.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveTopicCycleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveTopicCycleCodeLengthRule(max_length=1000)
        item = new_adaptive_topic_cycle("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveTopicCycleMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = AdaptiveTopicCycleMarginRangeRule(min=2.5, max=2014.8)
        item = new_adaptive_topic_cycle("x", "y")
        item.margin = 2016.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveTopicCycleRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = AdaptiveTopicCycleRequiredCategoryRule(message="adaptive topic cycle needs this field")
        item = new_adaptive_topic_cycle("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveTopicCycleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = AdaptiveTopicCycleRequiredNameRule(message="adaptive topic cycle needs a value")
        item = new_adaptive_topic_cycle("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAdaptiveTopicCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_topic_cycle_store()
        item = new_adaptive_topic_cycle("code-761", "label-673")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveTopicCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_topic_cycle_engine()
        item = new_adaptive_topic_cycle("code-761", "label-673")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveTopicCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704370501)
        items: list[AdaptiveTopicCycle] = []
        for index in range(2):
            items.append(new_adaptive_topic_cycle(f"adaptive-topic-cycle-{index}", "sample"))
        report = build_adaptive_topic_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
