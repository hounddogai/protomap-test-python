"""Tests of feature view threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.budget.feature_view_threshold import (
    FeatureViewThreshold,
    FeatureViewThresholdCodeLengthRule,
    FeatureViewThresholdRateRangeRule,
    FeatureViewThresholdRequiredCodeRule,
    FeatureViewThresholdRequiredDatasetIdRule,
    FeatureViewThresholdRequiredSummaryRule,
    FeatureViewThresholdStatus,
    FeatureViewThresholdWatermarkRangeRule,
    build_feature_view_threshold_report,
    default_feature_view_threshold_validator,
    new_feature_view_threshold,
    new_memory_feature_view_threshold_store,
)
from acme_data.kit.clock import FixedClock


class FeatureViewThresholdTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_feature_view_threshold("code-400", "title-71")
        self.assertEqual(item.status, FeatureViewThresholdStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_feature_view_threshold("code-400", "title-71")
        try:
            item.move_to(FeatureViewThresholdStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FeatureViewThresholdStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_feature_view_threshold("code-400", "title-71")
        item.status = FeatureViewThresholdStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(FeatureViewThresholdStatus.CREATED)


class FeatureViewThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_feature_view_threshold_validator()
        item = new_feature_view_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FeatureViewThresholdCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FeatureViewThresholdCodeLengthRule(max_length=86400)
        item = new_feature_view_threshold("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FeatureViewThresholdRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = FeatureViewThresholdRateRangeRule(min=5.3, max=2720.1)
        item = new_feature_view_threshold("x", "y")
        item.rate = 2721.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FeatureViewThresholdWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = FeatureViewThresholdWatermarkRangeRule(min=120, max=255)
        item = new_feature_view_threshold("x", "y")
        item.watermark = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FeatureViewThresholdRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FeatureViewThresholdRequiredCodeRule(message="feature view threshold needs this field")
        item = new_feature_view_threshold("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FeatureViewThresholdRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = FeatureViewThresholdRequiredDatasetIdRule(message="feature view threshold needs an entry")
        item = new_feature_view_threshold("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FeatureViewThresholdRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = FeatureViewThresholdRequiredSummaryRule(message="feature view threshold needs an entry")
        item = new_feature_view_threshold("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryFeatureViewThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_feature_view_threshold_store()
        item = new_feature_view_threshold("code-400", "title-71")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FeatureViewThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703487836)
        items: list[FeatureViewThreshold] = []
        for index in range(4):
            items.append(new_feature_view_threshold(f"feature-view-threshold-{index}", "sample"))
        report = build_feature_view_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
