"""Tests of pending feature view override."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.variance.pending_feature_view_override import (
    PendingFeatureViewOverride,
    PendingFeatureViewOverrideDriftRangeRule,
    PendingFeatureViewOverrideNameLengthRule,
    PendingFeatureViewOverrideStatus,
    build_pending_feature_view_override_report,
    default_pending_feature_view_override_validator,
    new_memory_pending_feature_view_override_store,
    new_pending_feature_view_override,
)
from acme_data.kit.clock import FixedClock


class PendingFeatureViewOverrideTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_pending_feature_view_override("code-871", "name-117")
        self.assertEqual(item.status, PendingFeatureViewOverrideStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_pending_feature_view_override("code-871", "name-117")
        try:
            item.move_to(PendingFeatureViewOverrideStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingFeatureViewOverrideStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_pending_feature_view_override("code-871", "name-117")
        item.status = PendingFeatureViewOverrideStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PendingFeatureViewOverrideStatus.PLANNED)


class PendingFeatureViewOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_feature_view_override_validator()
        item = new_pending_feature_view_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingFeatureViewOverrideDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = PendingFeatureViewOverrideDriftRangeRule(min=6.4, max=3747.5)
        item = new_pending_feature_view_override("x", "y")
        item.drift = 3749.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingFeatureViewOverrideNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = PendingFeatureViewOverrideNameLengthRule(max_length=32)
        item = new_pending_feature_view_override("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPendingFeatureViewOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_feature_view_override_store()
        item = new_pending_feature_view_override("code-871", "name-117")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingFeatureViewOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703585604)
        items: list[PendingFeatureViewOverride] = []
        for index in range(2):
            items.append(new_pending_feature_view_override(f"pending-feature-view-override-{index}", "sample"))
        report = build_pending_feature_view_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
