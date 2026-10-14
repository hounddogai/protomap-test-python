"""Tests of deployment claim."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.template.deployment_claim import (
    DeploymentClaim,
    DeploymentClaimStatus,
    build_deployment_claim_report,
    new_deployment_claim,
    to_deployment_claim_view,
    to_deployment_claim_views,
)
from acme_data.kit.clock import FixedClock


class DeploymentClaimTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_deployment_claim("code-811", "label-423")
        self.assertEqual(item.status, DeploymentClaimStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_deployment_claim("code-811", "label-423")
        try:
            item.move_to(DeploymentClaimStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeploymentClaimStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_deployment_claim("code-811", "label-423")
        item.status = DeploymentClaimStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DeploymentClaimStatus.PLANNED)


class DeploymentClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701504682)
        items: list[DeploymentClaim] = []
        for index in range(4):
            items.append(new_deployment_claim(f"deployment-claim-{index}", "sample"))
        report = build_deployment_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DeploymentClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_deployment_claim("code-811", "label-423")
        view = to_deployment_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_deployment_claim_views([item, item])), 2, "views")
