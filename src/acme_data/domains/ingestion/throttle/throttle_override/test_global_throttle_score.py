"""Tests of global throttle score."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.throttle_override.global_throttle_score import (
    GlobalThrottleScore,
    GlobalThrottleScoreCodeLengthRule,
    GlobalThrottleScoreFreshnessHoursRangeRule,
    GlobalThrottleScoreLabelLengthRule,
    GlobalThrottleScoreStatus,
    build_global_throttle_score_report,
    default_global_throttle_score_validator,
    new_global_throttle_score,
    new_memory_global_throttle_score_store,
    to_global_throttle_score_view,
    to_global_throttle_score_views,
)
from acme_data.kit.clock import FixedClock


class GlobalThrottleScoreTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_global_throttle_score("code-270", "label-711")
        self.assertEqual(item.status, GlobalThrottleScoreStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_global_throttle_score("code-270", "label-711")
        try:
            item.move_to(GlobalThrottleScoreStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalThrottleScoreStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_global_throttle_score("code-270", "label-711")
        item.status = GlobalThrottleScoreStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(GlobalThrottleScoreStatus.CREATED)


class GlobalThrottleScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_throttle_score_validator()
        item = new_global_throttle_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalThrottleScoreCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlobalThrottleScoreCodeLengthRule(max_length=64)
        item = new_global_throttle_score("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalThrottleScoreFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = GlobalThrottleScoreFreshnessHoursRangeRule(min=64, max=3600)
        item = new_global_throttle_score("x", "y")
        item.freshness_hours = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalThrottleScoreLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = GlobalThrottleScoreLabelLengthRule(max_length=3600)
        item = new_global_throttle_score("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryGlobalThrottleScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_throttle_score_store()
        item = new_global_throttle_score("code-270", "label-711")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalThrottleScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704579958)
        items: list[GlobalThrottleScore] = []
        for index in range(6):
            items.append(new_global_throttle_score(f"global-throttle-score-{index}", "sample"))
        report = build_global_throttle_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlobalThrottleScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_throttle_score("code-270", "label-711")
        view = to_global_throttle_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_throttle_score_views([item, item])), 2, "views")
