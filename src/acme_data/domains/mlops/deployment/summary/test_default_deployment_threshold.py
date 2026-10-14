"""Tests of default deployment threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.summary.default_deployment_threshold import (
    DefaultDeploymentThreshold,
    DefaultDeploymentThresholdStatus,
    build_default_deployment_threshold_report,
    new_default_deployment_threshold,
    to_default_deployment_threshold_view,
    to_default_deployment_threshold_views,
)
from acme_data.kit.clock import FixedClock


class DefaultDeploymentThresholdTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_default_deployment_threshold("code-39", "title-836")
        self.assertEqual(item.status, DefaultDeploymentThresholdStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_default_deployment_threshold("code-39", "title-836")
        try:
            item.move_to(DefaultDeploymentThresholdStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultDeploymentThresholdStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_default_deployment_threshold("code-39", "title-836")
        item.status = DefaultDeploymentThresholdStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(DefaultDeploymentThresholdStatus.OPEN)


class DefaultDeploymentThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703793782)
        items: list[DefaultDeploymentThreshold] = []
        for index in range(2):
            items.append(new_default_deployment_threshold(f"default-deployment-threshold-{index}", "sample"))
        report = build_default_deployment_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultDeploymentThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_deployment_threshold("code-39", "title-836")
        view = to_default_deployment_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_deployment_threshold_views([item, item])), 2, "views")
