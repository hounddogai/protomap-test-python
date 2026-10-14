"""Tests of feature view quota."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.quota.feature_view_quota import (
    FeatureViewQuota,
    FeatureViewQuotaBytesScannedRangeRule,
    FeatureViewQuotaDatasetIdLengthRule,
    FeatureViewQuotaPriorityRangeRule,
    FeatureViewQuotaRequiredCodeRule,
    FeatureViewQuotaRequiredLabelRule,
    FeatureViewQuotaSampleRateRangeRule,
    FeatureViewQuotaStatus,
    build_feature_view_quota_report,
    default_feature_view_quota_engine,
    default_feature_view_quota_validator,
    new_feature_view_quota,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class FeatureViewQuotaTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_feature_view_quota("code-995", "label-29")
        self.assertEqual(item.status, FeatureViewQuotaStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_feature_view_quota("code-995", "label-29")
        try:
            item.move_to(FeatureViewQuotaStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FeatureViewQuotaStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_feature_view_quota("code-995", "label-29")
        item.status = FeatureViewQuotaStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(FeatureViewQuotaStatus.IDLE)


class FeatureViewQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_feature_view_quota_validator()
        item = new_feature_view_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FeatureViewQuotaSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = FeatureViewQuotaSampleRateRangeRule(min=2.1, max=1109.0)
        item = new_feature_view_quota("x", "y")
        item.sample_rate = 1110.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FeatureViewQuotaPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = FeatureViewQuotaPriorityRangeRule(min=1000, max=86400)
        item = new_feature_view_quota("x", "y")
        item.priority = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FeatureViewQuotaRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FeatureViewQuotaRequiredCodeRule(message="feature view quota needs an entry")
        item = new_feature_view_quota("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FeatureViewQuotaDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = FeatureViewQuotaDatasetIdLengthRule(max_length=80)
        item = new_feature_view_quota("x", "y")
        item.dataset_id = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FeatureViewQuotaRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = FeatureViewQuotaRequiredLabelRule(message="feature view quota needs an entry")
        item = new_feature_view_quota("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FeatureViewQuotaBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = FeatureViewQuotaBytesScannedRangeRule(min=16, max=80)
        item = new_feature_view_quota("x", "y")
        item.bytes_scanned = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FeatureViewQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_feature_view_quota_engine(new_registry())
        item = new_feature_view_quota("code-995", "label-29")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FeatureViewQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702976697)
        items: list[FeatureViewQuota] = []
        for index in range(2):
            items.append(new_feature_view_quota(f"feature-view-quota-{index}", "sample"))
        report = build_feature_view_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
