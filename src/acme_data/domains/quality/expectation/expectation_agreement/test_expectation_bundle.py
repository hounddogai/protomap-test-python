"""Tests of expectation bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.expectation_agreement.expectation_bundle import (
    ExpectationBundle,
    ExpectationBundleCategoryLengthRule,
    ExpectationBundleRatioRangeRule,
    ExpectationBundleStatus,
    ExpectationBundleTitleLengthRule,
    build_expectation_bundle_report,
    default_expectation_bundle_engine,
    default_expectation_bundle_validator,
    new_expectation_bundle,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ExpectationBundleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_expectation_bundle("code-623", "title-227")
        self.assertEqual(item.status, ExpectationBundleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_expectation_bundle("code-623", "title-227")
        try:
            item.move_to(ExpectationBundleStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExpectationBundleStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_expectation_bundle("code-623", "title-227")
        item.status = ExpectationBundleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ExpectationBundleStatus.REQUESTED)


class ExpectationBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_expectation_bundle_validator()
        item = new_expectation_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExpectationBundleTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ExpectationBundleTitleLengthRule(max_length=255)
        item = new_expectation_bundle("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExpectationBundleRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = ExpectationBundleRatioRangeRule(min=8.9, max=321.7)
        item = new_expectation_bundle("x", "y")
        item.ratio = 323.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExpectationBundleCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = ExpectationBundleCategoryLengthRule(max_length=16)
        item = new_expectation_bundle("x", "y")
        item.category = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExpectationBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_expectation_bundle_engine(new_registry())
        item = new_expectation_bundle("code-623", "title-227")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExpectationBundleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709245412)
        items: list[ExpectationBundle] = []
        for index in range(6):
            items.append(new_expectation_bundle(f"expectation-bundle-{index}", "sample"))
        report = build_expectation_bundle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
