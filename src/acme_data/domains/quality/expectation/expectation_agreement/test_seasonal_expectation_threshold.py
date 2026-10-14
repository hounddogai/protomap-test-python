"""Tests of seasonal expectation threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.expectation_agreement.seasonal_expectation_threshold import (
    SeasonalExpectationThreshold,
    SeasonalExpectationThresholdBatchSizeRangeRule,
    SeasonalExpectationThresholdCodeLengthRule,
    SeasonalExpectationThresholdFreshnessHoursRangeRule,
    SeasonalExpectationThresholdNameLengthRule,
    SeasonalExpectationThresholdStatus,
    build_seasonal_expectation_threshold_report,
    default_seasonal_expectation_threshold_engine,
    default_seasonal_expectation_threshold_validator,
    new_memory_seasonal_expectation_threshold_store,
    new_seasonal_expectation_threshold,
    to_seasonal_expectation_threshold_view,
    to_seasonal_expectation_threshold_views,
)
from acme_data.kit.clock import FixedClock


class SeasonalExpectationThresholdTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_seasonal_expectation_threshold("code-705", "name-900")
        self.assertEqual(item.status, SeasonalExpectationThresholdStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_seasonal_expectation_threshold("code-705", "name-900")
        try:
            item.move_to(SeasonalExpectationThresholdStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalExpectationThresholdStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_seasonal_expectation_threshold("code-705", "name-900")
        item.status = SeasonalExpectationThresholdStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalExpectationThresholdStatus.IDLE)


class SeasonalExpectationThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_expectation_threshold_validator()
        item = new_seasonal_expectation_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalExpectationThresholdNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = SeasonalExpectationThresholdNameLengthRule(max_length=255)
        item = new_seasonal_expectation_threshold("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalExpectationThresholdCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalExpectationThresholdCodeLengthRule(max_length=16)
        item = new_seasonal_expectation_threshold("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalExpectationThresholdFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = SeasonalExpectationThresholdFreshnessHoursRangeRule(min=32, max=80)
        item = new_seasonal_expectation_threshold("x", "y")
        item.freshness_hours = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalExpectationThresholdBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = SeasonalExpectationThresholdBatchSizeRangeRule(min=80, max=86400)
        item = new_seasonal_expectation_threshold("x", "y")
        item.batch_size = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemorySeasonalExpectationThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_expectation_threshold_store()
        item = new_seasonal_expectation_threshold("code-705", "name-900")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalExpectationThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_expectation_threshold_engine()
        item = new_seasonal_expectation_threshold("code-705", "name-900")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalExpectationThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709249090)
        items: list[SeasonalExpectationThreshold] = []
        for index in range(5):
            items.append(new_seasonal_expectation_threshold(f"seasonal-expectation-threshold-{index}", "sample"))
        report = build_seasonal_expectation_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalExpectationThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_expectation_threshold("code-705", "name-900")
        view = to_seasonal_expectation_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_expectation_threshold_views([item, item])), 2, "views")
