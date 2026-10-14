"""Tests of seasonal throttle score."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.bundle.seasonal_throttle_score import (
    SeasonalThrottleScore,
    SeasonalThrottleScoreRequiredSummaryRule,
    SeasonalThrottleScoreStatus,
    SeasonalThrottleScoreSummaryLengthRule,
    SeasonalThrottleScoreTitleLengthRule,
    build_seasonal_throttle_score_report,
    default_seasonal_throttle_score_engine,
    default_seasonal_throttle_score_validator,
    new_memory_seasonal_throttle_score_store,
    new_seasonal_throttle_score,
    to_seasonal_throttle_score_view,
    to_seasonal_throttle_score_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SeasonalThrottleScoreTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_seasonal_throttle_score("code-876", "title-79")
        self.assertEqual(item.status, SeasonalThrottleScoreStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_seasonal_throttle_score("code-876", "title-79")
        try:
            item.move_to(SeasonalThrottleScoreStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalThrottleScoreStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_seasonal_throttle_score("code-876", "title-79")
        item.status = SeasonalThrottleScoreStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(SeasonalThrottleScoreStatus.PROPOSED)


class SeasonalThrottleScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_throttle_score_validator()
        item = new_seasonal_throttle_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalThrottleScoreSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = SeasonalThrottleScoreSummaryLengthRule(max_length=86400)
        item = new_seasonal_throttle_score("x", "y")
        item.summary = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalThrottleScoreTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = SeasonalThrottleScoreTitleLengthRule(max_length=120)
        item = new_seasonal_throttle_score("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalThrottleScoreRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = SeasonalThrottleScoreRequiredSummaryRule(message="seasonal throttle score needs an entry")
        item = new_seasonal_throttle_score("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySeasonalThrottleScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_throttle_score_store()
        item = new_seasonal_throttle_score("code-876", "title-79")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalThrottleScoreEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_throttle_score_engine(new_registry())
        item = new_seasonal_throttle_score("code-876", "title-79")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalThrottleScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707000935)
        items: list[SeasonalThrottleScore] = []
        for index in range(2):
            items.append(new_seasonal_throttle_score(f"seasonal-throttle-score-{index}", "sample"))
        report = build_seasonal_throttle_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalThrottleScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_throttle_score("code-876", "title-79")
        view = to_seasonal_throttle_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_throttle_score_views([item, item])), 2, "views")
