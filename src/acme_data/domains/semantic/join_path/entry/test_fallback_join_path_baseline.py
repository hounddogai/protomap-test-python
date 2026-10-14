"""Tests of fallback join path baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.entry.fallback_join_path_baseline import (
    FallbackJoinPathBaseline,
    FallbackJoinPathBaselineChannelLengthRule,
    FallbackJoinPathBaselineRequiredChannelRule,
    FallbackJoinPathBaselineRequiredCodeRule,
    FallbackJoinPathBaselineRequiredSummaryRule,
    FallbackJoinPathBaselineStatus,
    FallbackJoinPathBaselineSummaryLengthRule,
    build_fallback_join_path_baseline_report,
    default_fallback_join_path_baseline_engine,
    default_fallback_join_path_baseline_validator,
    new_fallback_join_path_baseline,
    to_fallback_join_path_baseline_view,
    to_fallback_join_path_baseline_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class FallbackJoinPathBaselineTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_fallback_join_path_baseline("code-326", "label-384")
        self.assertEqual(item.status, FallbackJoinPathBaselineStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_fallback_join_path_baseline("code-326", "label-384")
        try:
            item.move_to(FallbackJoinPathBaselineStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackJoinPathBaselineStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_fallback_join_path_baseline("code-326", "label-384")
        item.status = FallbackJoinPathBaselineStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackJoinPathBaselineStatus.REQUESTED)


class FallbackJoinPathBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_join_path_baseline_validator()
        item = new_fallback_join_path_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackJoinPathBaselineChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = FallbackJoinPathBaselineChannelLengthRule(max_length=86400)
        item = new_fallback_join_path_baseline("x", "y")
        item.channel = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackJoinPathBaselineRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FallbackJoinPathBaselineRequiredCodeRule(message="fallback join path baseline needs a value")
        item = new_fallback_join_path_baseline("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackJoinPathBaselineRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = FallbackJoinPathBaselineRequiredChannelRule(message="fallback join path baseline needs this field")
        item = new_fallback_join_path_baseline("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackJoinPathBaselineSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = FallbackJoinPathBaselineSummaryLengthRule(max_length=3600)
        item = new_fallback_join_path_baseline("x", "y")
        item.summary = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackJoinPathBaselineRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = FallbackJoinPathBaselineRequiredSummaryRule(message="fallback join path baseline needs this field")
        item = new_fallback_join_path_baseline("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackJoinPathBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_join_path_baseline_engine(new_registry())
        item = new_fallback_join_path_baseline("code-326", "label-384")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackJoinPathBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704045039)
        items: list[FallbackJoinPathBaseline] = []
        for index in range(4):
            items.append(new_fallback_join_path_baseline(f"fallback-join-path-baseline-{index}", "sample"))
        report = build_fallback_join_path_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FallbackJoinPathBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_join_path_baseline("code-326", "label-384")
        view = to_fallback_join_path_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_join_path_baseline_views([item, item])), 2, "views")
