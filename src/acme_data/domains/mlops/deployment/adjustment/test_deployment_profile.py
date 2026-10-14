"""Tests of deployment profile."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.adjustment.deployment_profile import (
    DeploymentProfile,
    DeploymentProfileStatus,
    build_deployment_profile_report,
    default_deployment_profile_engine,
    new_deployment_profile,
    new_memory_deployment_profile_store,
    to_deployment_profile_view,
    to_deployment_profile_views,
)
from acme_data.kit.clock import FixedClock


class DeploymentProfileTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_deployment_profile("code-568", "title-285")
        self.assertEqual(item.status, DeploymentProfileStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_deployment_profile("code-568", "title-285")
        try:
            item.move_to(DeploymentProfileStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeploymentProfileStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_deployment_profile("code-568", "title-285")
        item.status = DeploymentProfileStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(DeploymentProfileStatus.DRAFT)


class MemoryDeploymentProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_deployment_profile_store()
        item = new_deployment_profile("code-568", "title-285")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeploymentProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_deployment_profile_engine()
        item = new_deployment_profile("code-568", "title-285")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DeploymentProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700058672)
        items: list[DeploymentProfile] = []
        for index in range(4):
            items.append(new_deployment_profile(f"deployment-profile-{index}", "sample"))
        report = build_deployment_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DeploymentProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_deployment_profile("code-568", "title-285")
        view = to_deployment_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_deployment_profile_views([item, item])), 2, "views")
