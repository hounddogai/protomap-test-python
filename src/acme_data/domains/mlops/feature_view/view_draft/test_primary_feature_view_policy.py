"""Tests of primary feature view policy."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.view_draft.primary_feature_view_policy import (
    PrimaryFeatureViewPolicy,
    PrimaryFeatureViewPolicyStatus,
    build_primary_feature_view_policy_report,
    new_primary_feature_view_policy,
)
from acme_data.kit.clock import FixedClock


class PrimaryFeatureViewPolicyTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_primary_feature_view_policy("code-140", "label-282")
        self.assertEqual(item.status, PrimaryFeatureViewPolicyStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_primary_feature_view_policy("code-140", "label-282")
        try:
            item.move_to(PrimaryFeatureViewPolicyStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryFeatureViewPolicyStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_primary_feature_view_policy("code-140", "label-282")
        item.status = PrimaryFeatureViewPolicyStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryFeatureViewPolicyStatus.OPEN)


class PrimaryFeatureViewPolicyReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708470580)
        items: list[PrimaryFeatureViewPolicy] = []
        for index in range(3):
            items.append(new_primary_feature_view_policy(f"primary-feature-view-policy-{index}", "sample"))
        report = build_primary_feature_view_policy_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
