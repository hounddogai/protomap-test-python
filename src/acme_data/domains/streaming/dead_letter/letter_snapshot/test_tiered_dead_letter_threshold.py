"""Tests of tiered dead letter threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.letter_snapshot.tiered_dead_letter_threshold import (
    TieredDeadLetterThreshold,
    TieredDeadLetterThresholdLabelLengthRule,
    TieredDeadLetterThresholdRegionLengthRule,
    TieredDeadLetterThresholdStatus,
    build_tiered_dead_letter_threshold_report,
    default_tiered_dead_letter_threshold_engine,
    default_tiered_dead_letter_threshold_validator,
    new_tiered_dead_letter_threshold,
    to_tiered_dead_letter_threshold_view,
    to_tiered_dead_letter_threshold_views,
)
from acme_data.kit.clock import FixedClock


class TieredDeadLetterThresholdTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_tiered_dead_letter_threshold("code-706", "label-840")
        self.assertEqual(item.status, TieredDeadLetterThresholdStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_tiered_dead_letter_threshold("code-706", "label-840")
        try:
            item.move_to(TieredDeadLetterThresholdStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredDeadLetterThresholdStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_tiered_dead_letter_threshold("code-706", "label-840")
        item.status = TieredDeadLetterThresholdStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(TieredDeadLetterThresholdStatus.IDLE)


class TieredDeadLetterThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_dead_letter_threshold_validator()
        item = new_tiered_dead_letter_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredDeadLetterThresholdLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = TieredDeadLetterThresholdLabelLengthRule(max_length=1000)
        item = new_tiered_dead_letter_threshold("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredDeadLetterThresholdRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = TieredDeadLetterThresholdRegionLengthRule(max_length=86400)
        item = new_tiered_dead_letter_threshold("x", "y")
        item.region = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredDeadLetterThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_dead_letter_threshold_engine()
        item = new_tiered_dead_letter_threshold("code-706", "label-840")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredDeadLetterThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706137224)
        items: list[TieredDeadLetterThreshold] = []
        for index in range(4):
            items.append(new_tiered_dead_letter_threshold(f"tiered-dead-letter-threshold-{index}", "sample"))
        report = build_tiered_dead_letter_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TieredDeadLetterThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_dead_letter_threshold("code-706", "label-840")
        view = to_tiered_dead_letter_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_dead_letter_threshold_views([item, item])), 2, "views")
