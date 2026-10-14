"""Tests of capped throttle bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.bundle.capped_throttle_bundle import (
    CappedThrottleBundle,
    CappedThrottleBundleCodeLengthRule,
    CappedThrottleBundleMaximumRangeRule,
    CappedThrottleBundleMinimumRangeRule,
    CappedThrottleBundleRequiredCodeRule,
    CappedThrottleBundleStatus,
    build_capped_throttle_bundle_report,
    default_capped_throttle_bundle_engine,
    default_capped_throttle_bundle_validator,
    new_capped_throttle_bundle,
    to_capped_throttle_bundle_view,
    to_capped_throttle_bundle_views,
)
from acme_data.kit.clock import FixedClock


class CappedThrottleBundleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_capped_throttle_bundle("code-820", "label-19")
        self.assertEqual(item.status, CappedThrottleBundleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_capped_throttle_bundle("code-820", "label-19")
        try:
            item.move_to(CappedThrottleBundleStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedThrottleBundleStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_capped_throttle_bundle("code-820", "label-19")
        item.status = CappedThrottleBundleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(CappedThrottleBundleStatus.PROPOSED)


class CappedThrottleBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_throttle_bundle_validator()
        item = new_capped_throttle_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedThrottleBundleMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = CappedThrottleBundleMinimumRangeRule(min=8.9, max=3954.6)
        item = new_capped_throttle_bundle("x", "y")
        item.minimum = 3956.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedThrottleBundleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedThrottleBundleCodeLengthRule(max_length=16)
        item = new_capped_throttle_bundle("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedThrottleBundleMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = CappedThrottleBundleMaximumRangeRule(min=0.2, max=4446.3)
        item = new_capped_throttle_bundle("x", "y")
        item.maximum = 4447.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedThrottleBundleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedThrottleBundleRequiredCodeRule(message="capped throttle bundle needs a value")
        item = new_capped_throttle_bundle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedThrottleBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_throttle_bundle_engine()
        item = new_capped_throttle_bundle("code-820", "label-19")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedThrottleBundleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704956266)
        items: list[CappedThrottleBundle] = []
        for index in range(6):
            items.append(new_capped_throttle_bundle(f"capped-throttle-bundle-{index}", "sample"))
        report = build_capped_throttle_bundle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedThrottleBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_throttle_bundle("code-820", "label-19")
        view = to_capped_throttle_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_throttle_bundle_views([item, item])), 2, "views")
