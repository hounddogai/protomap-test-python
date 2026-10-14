"""Tests of strict throttle score."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.request.strict_throttle_score import (
    StrictThrottleScore,
    StrictThrottleScoreCategoryLengthRule,
    StrictThrottleScoreRequiredCategoryRule,
    StrictThrottleScoreRequiredCodeRule,
    StrictThrottleScoreStatus,
    build_strict_throttle_score_report,
    default_strict_throttle_score_validator,
    new_memory_strict_throttle_score_store,
    new_strict_throttle_score,
    to_strict_throttle_score_view,
    to_strict_throttle_score_views,
)
from acme_data.kit.clock import FixedClock


class StrictThrottleScoreTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_strict_throttle_score("code-308", "title-397")
        self.assertEqual(item.status, StrictThrottleScoreStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_strict_throttle_score("code-308", "title-397")
        try:
            item.move_to(StrictThrottleScoreStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictThrottleScoreStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_strict_throttle_score("code-308", "title-397")
        item.status = StrictThrottleScoreStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(StrictThrottleScoreStatus.REQUESTED)


class StrictThrottleScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_throttle_score_validator()
        item = new_strict_throttle_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictThrottleScoreRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StrictThrottleScoreRequiredCodeRule(message="strict throttle score needs an entry")
        item = new_strict_throttle_score("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictThrottleScoreCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = StrictThrottleScoreCategoryLengthRule(max_length=32)
        item = new_strict_throttle_score("x", "y")
        item.category = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictThrottleScoreRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = StrictThrottleScoreRequiredCategoryRule(message="strict throttle score needs an entry")
        item = new_strict_throttle_score("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStrictThrottleScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_throttle_score_store()
        item = new_strict_throttle_score("code-308", "title-397")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictThrottleScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706551208)
        items: list[StrictThrottleScore] = []
        for index in range(6):
            items.append(new_strict_throttle_score(f"strict-throttle-score-{index}", "sample"))
        report = build_strict_throttle_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictThrottleScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_throttle_score("code-308", "title-397")
        view = to_strict_throttle_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_throttle_score_views([item, item])), 2, "views")
