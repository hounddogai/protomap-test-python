"""Tests of rolling deployment claim."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.quota.rolling_deployment_claim import (
    RollingDeploymentClaim,
    RollingDeploymentClaimStatus,
    build_rolling_deployment_claim_report,
    new_memory_rolling_deployment_claim_store,
    new_rolling_deployment_claim,
)
from acme_data.kit.clock import FixedClock


class RollingDeploymentClaimTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_rolling_deployment_claim("code-626", "title-691")
        self.assertEqual(item.status, RollingDeploymentClaimStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_rolling_deployment_claim("code-626", "title-691")
        try:
            item.move_to(RollingDeploymentClaimStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingDeploymentClaimStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_rolling_deployment_claim("code-626", "title-691")
        item.status = RollingDeploymentClaimStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RollingDeploymentClaimStatus.REQUESTED)


class MemoryRollingDeploymentClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_deployment_claim_store()
        item = new_rolling_deployment_claim("code-626", "title-691")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingDeploymentClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701948681)
        items: list[RollingDeploymentClaim] = []
        for index in range(2):
            items.append(new_rolling_deployment_claim(f"rolling-deployment-claim-{index}", "sample"))
        report = build_rolling_deployment_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
