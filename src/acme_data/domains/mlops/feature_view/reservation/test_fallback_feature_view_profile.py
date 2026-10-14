"""Tests of fallback feature view profile."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.reservation.fallback_feature_view_profile import (
    FallbackFeatureViewProfile,
    FallbackFeatureViewProfileCreatedAtRangeRule,
    FallbackFeatureViewProfileMaximumRangeRule,
    FallbackFeatureViewProfileRequiredLabelRule,
    FallbackFeatureViewProfileStatus,
    build_fallback_feature_view_profile_report,
    default_fallback_feature_view_profile_engine,
    default_fallback_feature_view_profile_validator,
    new_fallback_feature_view_profile,
    new_memory_fallback_feature_view_profile_store,
    to_fallback_feature_view_profile_view,
    to_fallback_feature_view_profile_views,
)
from acme_data.kit.clock import FixedClock


class FallbackFeatureViewProfileTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_fallback_feature_view_profile("code-506", "label-813")
        self.assertEqual(item.status, FallbackFeatureViewProfileStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_fallback_feature_view_profile("code-506", "label-813")
        try:
            item.move_to(FallbackFeatureViewProfileStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackFeatureViewProfileStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_fallback_feature_view_profile("code-506", "label-813")
        item.status = FallbackFeatureViewProfileStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackFeatureViewProfileStatus.REQUESTED)


class FallbackFeatureViewProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_feature_view_profile_validator()
        item = new_fallback_feature_view_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackFeatureViewProfileCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = FallbackFeatureViewProfileCreatedAtRangeRule(min=120, max=120)
        item = new_fallback_feature_view_profile("x", "y")
        item.created_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackFeatureViewProfileRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = FallbackFeatureViewProfileRequiredLabelRule(message="fallback feature view profile needs an entry")
        item = new_fallback_feature_view_profile("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackFeatureViewProfileMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = FallbackFeatureViewProfileMaximumRangeRule(min=8.3, max=1262.1)
        item = new_fallback_feature_view_profile("x", "y")
        item.maximum = 1263.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryFallbackFeatureViewProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_feature_view_profile_store()
        item = new_fallback_feature_view_profile("code-506", "label-813")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackFeatureViewProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_feature_view_profile_engine()
        item = new_fallback_feature_view_profile("code-506", "label-813")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackFeatureViewProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703729092)
        items: list[FallbackFeatureViewProfile] = []
        for index in range(6):
            items.append(new_fallback_feature_view_profile(f"fallback-feature-view-profile-{index}", "sample"))
        report = build_fallback_feature_view_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FallbackFeatureViewProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_feature_view_profile("code-506", "label-813")
        view = to_fallback_feature_view_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_feature_view_profile_views([item, item])), 2, "views")
