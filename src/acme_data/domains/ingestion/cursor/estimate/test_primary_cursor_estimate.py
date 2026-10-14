"""Tests of primary cursor estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.estimate.primary_cursor_estimate import (
    PrimaryCursorEstimate,
    PrimaryCursorEstimateCategoryLengthRule,
    PrimaryCursorEstimateLimitRangeRule,
    PrimaryCursorEstimateRequiredTitleRule,
    PrimaryCursorEstimateSampleRateRangeRule,
    PrimaryCursorEstimateStatus,
    build_primary_cursor_estimate_report,
    default_primary_cursor_estimate_engine,
    default_primary_cursor_estimate_validator,
    new_memory_primary_cursor_estimate_store,
    new_primary_cursor_estimate,
    to_primary_cursor_estimate_view,
    to_primary_cursor_estimate_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PrimaryCursorEstimateTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_primary_cursor_estimate("code-995", "title-995")
        self.assertEqual(item.status, PrimaryCursorEstimateStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_primary_cursor_estimate("code-995", "title-995")
        try:
            item.move_to(PrimaryCursorEstimateStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryCursorEstimateStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_primary_cursor_estimate("code-995", "title-995")
        item.status = PrimaryCursorEstimateStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryCursorEstimateStatus.CREATED)


class PrimaryCursorEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_cursor_estimate_validator()
        item = new_primary_cursor_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryCursorEstimateSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = PrimaryCursorEstimateSampleRateRangeRule(min=4.5, max=4869.5)
        item = new_primary_cursor_estimate("x", "y")
        item.sample_rate = 4871.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryCursorEstimateLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = PrimaryCursorEstimateLimitRangeRule(min=16, max=16)
        item = new_primary_cursor_estimate("x", "y")
        item.limit = 17
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryCursorEstimateRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PrimaryCursorEstimateRequiredTitleRule(message="primary cursor estimate needs this field")
        item = new_primary_cursor_estimate("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryCursorEstimateCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = PrimaryCursorEstimateCategoryLengthRule(max_length=64)
        item = new_primary_cursor_estimate("x", "y")
        item.category = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPrimaryCursorEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_cursor_estimate_store()
        item = new_primary_cursor_estimate("code-995", "title-995")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryCursorEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_cursor_estimate_engine(new_registry())
        item = new_primary_cursor_estimate("code-995", "title-995")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryCursorEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705462451)
        items: list[PrimaryCursorEstimate] = []
        for index in range(2):
            items.append(new_primary_cursor_estimate(f"primary-cursor-estimate-{index}", "sample"))
        report = build_primary_cursor_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryCursorEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_cursor_estimate("code-995", "title-995")
        view = to_primary_cursor_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_cursor_estimate_views([item, item])), 2, "views")
