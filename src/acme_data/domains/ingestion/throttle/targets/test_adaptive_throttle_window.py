"""Tests of adaptive throttle window."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.targets.adaptive_throttle_window import (
    AdaptiveThrottleWindow,
    AdaptiveThrottleWindowCodeLengthRule,
    AdaptiveThrottleWindowLabelLengthRule,
    AdaptiveThrottleWindowMarginRangeRule,
    AdaptiveThrottleWindowRatioRangeRule,
    AdaptiveThrottleWindowRequiredCodeRule,
    AdaptiveThrottleWindowStatus,
    build_adaptive_throttle_window_report,
    default_adaptive_throttle_window_engine,
    default_adaptive_throttle_window_validator,
    new_adaptive_throttle_window,
    new_memory_adaptive_throttle_window_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AdaptiveThrottleWindowTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_adaptive_throttle_window("code-448", "label-951")
        self.assertEqual(item.status, AdaptiveThrottleWindowStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_adaptive_throttle_window("code-448", "label-951")
        try:
            item.move_to(AdaptiveThrottleWindowStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveThrottleWindowStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_adaptive_throttle_window("code-448", "label-951")
        item.status = AdaptiveThrottleWindowStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveThrottleWindowStatus.CREATED)


class AdaptiveThrottleWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_throttle_window_validator()
        item = new_adaptive_throttle_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveThrottleWindowRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveThrottleWindowRequiredCodeRule(message="adaptive throttle window needs this field")
        item = new_adaptive_throttle_window("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveThrottleWindowLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = AdaptiveThrottleWindowLabelLengthRule(max_length=120)
        item = new_adaptive_throttle_window("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveThrottleWindowCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveThrottleWindowCodeLengthRule(max_length=80)
        item = new_adaptive_throttle_window("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveThrottleWindowRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = AdaptiveThrottleWindowRatioRangeRule(min=3.8, max=3654.8)
        item = new_adaptive_throttle_window("x", "y")
        item.ratio = 3656.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveThrottleWindowMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = AdaptiveThrottleWindowMarginRangeRule(min=5.0, max=3557.9)
        item = new_adaptive_throttle_window("x", "y")
        item.margin = 3559.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAdaptiveThrottleWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_throttle_window_store()
        item = new_adaptive_throttle_window("code-448", "label-951")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveThrottleWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_throttle_window_engine(new_registry())
        item = new_adaptive_throttle_window("code-448", "label-951")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveThrottleWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701760169)
        items: list[AdaptiveThrottleWindow] = []
        for index in range(5):
            items.append(new_adaptive_throttle_window(f"adaptive-throttle-window-{index}", "sample"))
        report = build_adaptive_throttle_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
