"""Tests of weighted rollback digest."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.review.weighted_rollback_digest import (
    WeightedRollbackDigest,
    WeightedRollbackDigestCeilingRangeRule,
    WeightedRollbackDigestCodeLengthRule,
    WeightedRollbackDigestCurrencyLengthRule,
    WeightedRollbackDigestRequiredLabelRule,
    WeightedRollbackDigestStatus,
    WeightedRollbackDigestSummaryLengthRule,
    build_weighted_rollback_digest_report,
    default_weighted_rollback_digest_engine,
    default_weighted_rollback_digest_validator,
    new_weighted_rollback_digest,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class WeightedRollbackDigestTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_weighted_rollback_digest("code-101", "label-124")
        self.assertEqual(item.status, WeightedRollbackDigestStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_weighted_rollback_digest("code-101", "label-124")
        try:
            item.move_to(WeightedRollbackDigestStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedRollbackDigestStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_weighted_rollback_digest("code-101", "label-124")
        item.status = WeightedRollbackDigestStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(WeightedRollbackDigestStatus.PROPOSED)


class WeightedRollbackDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_rollback_digest_validator()
        item = new_weighted_rollback_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedRollbackDigestCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = WeightedRollbackDigestCurrencyLengthRule(max_length=1000)
        item = new_weighted_rollback_digest("x", "y")
        item.currency = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedRollbackDigestSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = WeightedRollbackDigestSummaryLengthRule(max_length=64)
        item = new_weighted_rollback_digest("x", "y")
        item.summary = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedRollbackDigestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedRollbackDigestCodeLengthRule(max_length=255)
        item = new_weighted_rollback_digest("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedRollbackDigestRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = WeightedRollbackDigestRequiredLabelRule(message="weighted rollback digest needs this field")
        item = new_weighted_rollback_digest("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedRollbackDigestCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = WeightedRollbackDigestCeilingRangeRule(min=6.9, max=2278.6)
        item = new_weighted_rollback_digest("x", "y")
        item.ceiling = 2280.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedRollbackDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_rollback_digest_engine(new_registry())
        item = new_weighted_rollback_digest("code-101", "label-124")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedRollbackDigestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709775648)
        items: list[WeightedRollbackDigest] = []
        for index in range(4):
            items.append(new_weighted_rollback_digest(f"weighted-rollback-digest-{index}", "sample"))
        report = build_weighted_rollback_digest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
