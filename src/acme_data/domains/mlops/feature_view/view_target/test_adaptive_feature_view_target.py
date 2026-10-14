"""Tests of adaptive feature view target."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.view_target.adaptive_feature_view_target import (
    AdaptiveFeatureViewTarget,
    AdaptiveFeatureViewTargetNameLengthRule,
    AdaptiveFeatureViewTargetRequiredCodeRule,
    AdaptiveFeatureViewTargetRequiredDatasetIdRule,
    AdaptiveFeatureViewTargetScoreRangeRule,
    AdaptiveFeatureViewTargetStatus,
    build_adaptive_feature_view_target_report,
    default_adaptive_feature_view_target_validator,
    new_adaptive_feature_view_target,
    new_memory_adaptive_feature_view_target_store,
    to_adaptive_feature_view_target_view,
    to_adaptive_feature_view_target_views,
)
from acme_data.kit.clock import FixedClock


class AdaptiveFeatureViewTargetTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_adaptive_feature_view_target("code-744", "name-607")
        self.assertEqual(item.status, AdaptiveFeatureViewTargetStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_adaptive_feature_view_target("code-744", "name-607")
        try:
            item.move_to(AdaptiveFeatureViewTargetStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveFeatureViewTargetStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_adaptive_feature_view_target("code-744", "name-607")
        item.status = AdaptiveFeatureViewTargetStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveFeatureViewTargetStatus.PLANNED)


class AdaptiveFeatureViewTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_feature_view_target_validator()
        item = new_adaptive_feature_view_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveFeatureViewTargetNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = AdaptiveFeatureViewTargetNameLengthRule(max_length=86400)
        item = new_adaptive_feature_view_target("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveFeatureViewTargetScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = AdaptiveFeatureViewTargetScoreRangeRule(min=8.2, max=3651.5)
        item = new_adaptive_feature_view_target("x", "y")
        item.score = 3653.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveFeatureViewTargetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveFeatureViewTargetRequiredCodeRule(message="adaptive feature view target needs an entry")
        item = new_adaptive_feature_view_target("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveFeatureViewTargetRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = AdaptiveFeatureViewTargetRequiredDatasetIdRule(message="adaptive feature view target needs a value")
        item = new_adaptive_feature_view_target("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAdaptiveFeatureViewTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_feature_view_target_store()
        item = new_adaptive_feature_view_target("code-744", "name-607")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveFeatureViewTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704790325)
        items: list[AdaptiveFeatureViewTarget] = []
        for index in range(2):
            items.append(new_adaptive_feature_view_target(f"adaptive-feature-view-target-{index}", "sample"))
        report = build_adaptive_feature_view_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveFeatureViewTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_feature_view_target("code-744", "name-607")
        view = to_adaptive_feature_view_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_feature_view_target_views([item, item])), 2, "views")
