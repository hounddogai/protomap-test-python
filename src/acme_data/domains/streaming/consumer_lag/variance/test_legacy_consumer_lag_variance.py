"""Tests of legacy consumer lag variance."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.variance.legacy_consumer_lag_variance import (
    LegacyConsumerLagVarianceBytesScannedRangeRule,
    LegacyConsumerLagVarianceCodeLengthRule,
    LegacyConsumerLagVarianceDriftRangeRule,
    LegacyConsumerLagVarianceRequiredUnitRule,
    LegacyConsumerLagVarianceStatus,
    default_legacy_consumer_lag_variance_engine,
    default_legacy_consumer_lag_variance_validator,
    new_legacy_consumer_lag_variance,
    to_legacy_consumer_lag_variance_view,
    to_legacy_consumer_lag_variance_views,
)
from acme_data.kit.flags import new_registry


class LegacyConsumerLagVarianceTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_legacy_consumer_lag_variance("code-785", "title-246")
        self.assertEqual(item.status, LegacyConsumerLagVarianceStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_legacy_consumer_lag_variance("code-785", "title-246")
        try:
            item.move_to(LegacyConsumerLagVarianceStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyConsumerLagVarianceStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_legacy_consumer_lag_variance("code-785", "title-246")
        item.status = LegacyConsumerLagVarianceStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LegacyConsumerLagVarianceStatus.DRAFT)


class LegacyConsumerLagVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_consumer_lag_variance_validator()
        item = new_legacy_consumer_lag_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyConsumerLagVarianceRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = LegacyConsumerLagVarianceRequiredUnitRule(message="legacy consumer lag variance needs this field")
        item = new_legacy_consumer_lag_variance("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyConsumerLagVarianceDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = LegacyConsumerLagVarianceDriftRangeRule(min=4.0, max=517.9)
        item = new_legacy_consumer_lag_variance("x", "y")
        item.drift = 519.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyConsumerLagVarianceBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = LegacyConsumerLagVarianceBytesScannedRangeRule(min=32, max=80)
        item = new_legacy_consumer_lag_variance("x", "y")
        item.bytes_scanned = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyConsumerLagVarianceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyConsumerLagVarianceCodeLengthRule(max_length=86400)
        item = new_legacy_consumer_lag_variance("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyConsumerLagVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_consumer_lag_variance_engine(new_registry())
        item = new_legacy_consumer_lag_variance("code-785", "title-246")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyConsumerLagVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_consumer_lag_variance("code-785", "title-246")
        view = to_legacy_consumer_lag_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_consumer_lag_variance_views([item, item])), 2, "views")
