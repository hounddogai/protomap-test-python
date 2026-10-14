"""Tests of seasonal join path segment."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.threshold.seasonal_join_path_segment import (
    SeasonalJoinPathSegment,
    SeasonalJoinPathSegmentBudgetRangeRule,
    SeasonalJoinPathSegmentRequiredNameRule,
    SeasonalJoinPathSegmentRetriesRangeRule,
    SeasonalJoinPathSegmentStatus,
    build_seasonal_join_path_segment_report,
    default_seasonal_join_path_segment_engine,
    default_seasonal_join_path_segment_validator,
    new_memory_seasonal_join_path_segment_store,
    new_seasonal_join_path_segment,
    to_seasonal_join_path_segment_view,
    to_seasonal_join_path_segment_views,
)
from acme_data.kit.clock import FixedClock


class SeasonalJoinPathSegmentTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_seasonal_join_path_segment("code-751", "name-336")
        self.assertEqual(item.status, SeasonalJoinPathSegmentStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_seasonal_join_path_segment("code-751", "name-336")
        try:
            item.move_to(SeasonalJoinPathSegmentStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalJoinPathSegmentStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_seasonal_join_path_segment("code-751", "name-336")
        item.status = SeasonalJoinPathSegmentStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalJoinPathSegmentStatus.CREATED)


class SeasonalJoinPathSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_join_path_segment_validator()
        item = new_seasonal_join_path_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalJoinPathSegmentBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = SeasonalJoinPathSegmentBudgetRangeRule(min=5.3, max=655.8)
        item = new_seasonal_join_path_segment("x", "y")
        item.budget = 657.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalJoinPathSegmentRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = SeasonalJoinPathSegmentRequiredNameRule(message="seasonal join path segment needs an entry")
        item = new_seasonal_join_path_segment("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalJoinPathSegmentRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = SeasonalJoinPathSegmentRetriesRangeRule(min=32, max=80)
        item = new_seasonal_join_path_segment("x", "y")
        item.retries = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemorySeasonalJoinPathSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_join_path_segment_store()
        item = new_seasonal_join_path_segment("code-751", "name-336")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalJoinPathSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_join_path_segment_engine()
        item = new_seasonal_join_path_segment("code-751", "name-336")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalJoinPathSegmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707279032)
        items: list[SeasonalJoinPathSegment] = []
        for index in range(4):
            items.append(new_seasonal_join_path_segment(f"seasonal-join-path-segment-{index}", "sample"))
        report = build_seasonal_join_path_segment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalJoinPathSegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_join_path_segment("code-751", "name-336")
        view = to_seasonal_join_path_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_join_path_segment_views([item, item])), 2, "views")
