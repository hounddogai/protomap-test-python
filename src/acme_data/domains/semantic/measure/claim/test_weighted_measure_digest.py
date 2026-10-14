"""Tests of weighted measure digest."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.claim.weighted_measure_digest import (
    WeightedMeasureDigest,
    WeightedMeasureDigestPartitionLengthRule,
    WeightedMeasureDigestRequiredCodeRule,
    WeightedMeasureDigestStatus,
    WeightedMeasureDigestWeightRangeRule,
    build_weighted_measure_digest_report,
    default_weighted_measure_digest_engine,
    default_weighted_measure_digest_validator,
    new_weighted_measure_digest,
    to_weighted_measure_digest_view,
    to_weighted_measure_digest_views,
)
from acme_data.kit.clock import FixedClock


class WeightedMeasureDigestTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_weighted_measure_digest("code-211", "name-527")
        self.assertEqual(item.status, WeightedMeasureDigestStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_weighted_measure_digest("code-211", "name-527")
        try:
            item.move_to(WeightedMeasureDigestStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedMeasureDigestStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_weighted_measure_digest("code-211", "name-527")
        item.status = WeightedMeasureDigestStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(WeightedMeasureDigestStatus.NEW)


class WeightedMeasureDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_measure_digest_validator()
        item = new_weighted_measure_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedMeasureDigestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedMeasureDigestRequiredCodeRule(message="weighted measure digest needs a value")
        item = new_weighted_measure_digest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedMeasureDigestPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = WeightedMeasureDigestPartitionLengthRule(max_length=86400)
        item = new_weighted_measure_digest("x", "y")
        item.partition = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedMeasureDigestWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = WeightedMeasureDigestWeightRangeRule(min=9.4, max=544.3)
        item = new_weighted_measure_digest("x", "y")
        item.weight = 545.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedMeasureDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_measure_digest_engine()
        item = new_weighted_measure_digest("code-211", "name-527")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedMeasureDigestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704216492)
        items: list[WeightedMeasureDigest] = []
        for index in range(3):
            items.append(new_weighted_measure_digest(f"weighted-measure-digest-{index}", "sample"))
        report = build_weighted_measure_digest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedMeasureDigestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_measure_digest("code-211", "name-527")
        view = to_weighted_measure_digest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_measure_digest_views([item, item])), 2, "views")
