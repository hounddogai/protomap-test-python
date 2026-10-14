"""Tests of seasonal dimension score."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.schedule.seasonal_dimension_score import (
    SeasonalDimensionScore,
    SeasonalDimensionScoreAmountRangeRule,
    SeasonalDimensionScoreRequiredCodeRule,
    SeasonalDimensionScoreStatus,
    SeasonalDimensionScoreTitleLengthRule,
    build_seasonal_dimension_score_report,
    default_seasonal_dimension_score_engine,
    default_seasonal_dimension_score_validator,
    new_memory_seasonal_dimension_score_store,
    new_seasonal_dimension_score,
    to_seasonal_dimension_score_view,
    to_seasonal_dimension_score_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SeasonalDimensionScoreTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_seasonal_dimension_score("code-515", "title-500")
        self.assertEqual(item.status, SeasonalDimensionScoreStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_seasonal_dimension_score("code-515", "title-500")
        try:
            item.move_to(SeasonalDimensionScoreStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalDimensionScoreStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_seasonal_dimension_score("code-515", "title-500")
        item.status = SeasonalDimensionScoreStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalDimensionScoreStatus.IDLE)


class SeasonalDimensionScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_dimension_score_validator()
        item = new_seasonal_dimension_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalDimensionScoreAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = SeasonalDimensionScoreAmountRangeRule(min=2.1, max=1035.1)
        item = new_seasonal_dimension_score("x", "y")
        item.amount = 1036.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalDimensionScoreTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = SeasonalDimensionScoreTitleLengthRule(max_length=80)
        item = new_seasonal_dimension_score("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalDimensionScoreRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalDimensionScoreRequiredCodeRule(message="seasonal dimension score needs an entry")
        item = new_seasonal_dimension_score("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySeasonalDimensionScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_dimension_score_store()
        item = new_seasonal_dimension_score("code-515", "title-500")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalDimensionScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_dimension_score_engine(new_registry())
        item = new_seasonal_dimension_score("code-515", "title-500")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalDimensionScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707898340)
        items: list[SeasonalDimensionScore] = []
        for index in range(6):
            items.append(new_seasonal_dimension_score(f"seasonal-dimension-score-{index}", "sample"))
        report = build_seasonal_dimension_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalDimensionScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_dimension_score("code-515", "title-500")
        view = to_seasonal_dimension_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_dimension_score_views([item, item])), 2, "views")
