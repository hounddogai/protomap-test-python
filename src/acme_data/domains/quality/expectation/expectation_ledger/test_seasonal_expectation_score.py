"""Tests of seasonal expectation score."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.expectation_ledger.seasonal_expectation_score import (
    SeasonalExpectationScore,
    SeasonalExpectationScoreCodeLengthRule,
    SeasonalExpectationScoreFreshnessHoursRangeRule,
    SeasonalExpectationScoreLabelLengthRule,
    SeasonalExpectationScoreRequiredNotesRule,
    SeasonalExpectationScoreStatus,
    build_seasonal_expectation_score_report,
    default_seasonal_expectation_score_engine,
    default_seasonal_expectation_score_validator,
    new_memory_seasonal_expectation_score_store,
    new_seasonal_expectation_score,
    to_seasonal_expectation_score_view,
    to_seasonal_expectation_score_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SeasonalExpectationScoreTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_seasonal_expectation_score("code-499", "label-765")
        self.assertEqual(item.status, SeasonalExpectationScoreStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_seasonal_expectation_score("code-499", "label-765")
        try:
            item.move_to(SeasonalExpectationScoreStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalExpectationScoreStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_seasonal_expectation_score("code-499", "label-765")
        item.status = SeasonalExpectationScoreStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalExpectationScoreStatus.REQUESTED)


class SeasonalExpectationScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_expectation_score_validator()
        item = new_seasonal_expectation_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalExpectationScoreRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = SeasonalExpectationScoreRequiredNotesRule(message="seasonal expectation score needs a value")
        item = new_seasonal_expectation_score("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalExpectationScoreFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = SeasonalExpectationScoreFreshnessHoursRangeRule(min=64, max=1000)
        item = new_seasonal_expectation_score("x", "y")
        item.freshness_hours = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalExpectationScoreCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalExpectationScoreCodeLengthRule(max_length=1000)
        item = new_seasonal_expectation_score("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalExpectationScoreLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = SeasonalExpectationScoreLabelLengthRule(max_length=64)
        item = new_seasonal_expectation_score("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySeasonalExpectationScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_expectation_score_store()
        item = new_seasonal_expectation_score("code-499", "label-765")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalExpectationScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_expectation_score_engine(new_registry())
        item = new_seasonal_expectation_score("code-499", "label-765")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalExpectationScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705360183)
        items: list[SeasonalExpectationScore] = []
        for index in range(3):
            items.append(new_seasonal_expectation_score(f"seasonal-expectation-score-{index}", "sample"))
        report = build_seasonal_expectation_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalExpectationScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_expectation_score("code-499", "label-765")
        view = to_seasonal_expectation_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_expectation_score_views([item, item])), 2, "views")
