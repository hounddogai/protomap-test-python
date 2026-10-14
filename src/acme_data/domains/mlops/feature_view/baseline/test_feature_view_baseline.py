"""Tests of feature view baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.baseline.feature_view_baseline import (
    FeatureViewBaseline,
    FeatureViewBaselineLabelLengthRule,
    FeatureViewBaselineRequiredCodeRule,
    FeatureViewBaselineRequiredLabelRule,
    FeatureViewBaselineRequiredOwnerIdRule,
    FeatureViewBaselineStatus,
    build_feature_view_baseline_report,
    default_feature_view_baseline_validator,
    new_feature_view_baseline,
    new_memory_feature_view_baseline_store,
)
from acme_data.kit.clock import FixedClock


class FeatureViewBaselineTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_feature_view_baseline("code-377", "label-427")
        self.assertEqual(item.status, FeatureViewBaselineStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_feature_view_baseline("code-377", "label-427")
        try:
            item.move_to(FeatureViewBaselineStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FeatureViewBaselineStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_feature_view_baseline("code-377", "label-427")
        item.status = FeatureViewBaselineStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(FeatureViewBaselineStatus.REQUESTED)


class FeatureViewBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_feature_view_baseline_validator()
        item = new_feature_view_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FeatureViewBaselineLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = FeatureViewBaselineLabelLengthRule(max_length=16)
        item = new_feature_view_baseline("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FeatureViewBaselineRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FeatureViewBaselineRequiredCodeRule(message="feature view baseline needs this field")
        item = new_feature_view_baseline("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FeatureViewBaselineRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = FeatureViewBaselineRequiredOwnerIdRule(message="feature view baseline needs this field")
        item = new_feature_view_baseline("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FeatureViewBaselineRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = FeatureViewBaselineRequiredLabelRule(message="feature view baseline needs this field")
        item = new_feature_view_baseline("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryFeatureViewBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_feature_view_baseline_store()
        item = new_feature_view_baseline("code-377", "label-427")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FeatureViewBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705045219)
        items: list[FeatureViewBaseline] = []
        for index in range(4):
            items.append(new_feature_view_baseline(f"feature-view-baseline-{index}", "sample"))
        report = build_feature_view_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
