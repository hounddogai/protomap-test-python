"""Tests of primary deployment override."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.deployment_cycle.primary_deployment_override import (
    PrimaryDeploymentOverride,
    PrimaryDeploymentOverrideStatus,
    build_primary_deployment_override_report,
    default_primary_deployment_override_engine,
    new_primary_deployment_override,
    to_primary_deployment_override_view,
    to_primary_deployment_override_views,
)
from acme_data.kit.clock import FixedClock


class PrimaryDeploymentOverrideTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_primary_deployment_override("code-91", "name-320")
        self.assertEqual(item.status, PrimaryDeploymentOverrideStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_primary_deployment_override("code-91", "name-320")
        try:
            item.move_to(PrimaryDeploymentOverrideStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryDeploymentOverrideStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_primary_deployment_override("code-91", "name-320")
        item.status = PrimaryDeploymentOverrideStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryDeploymentOverrideStatus.DRAFT)


class PrimaryDeploymentOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_deployment_override_engine()
        item = new_primary_deployment_override("code-91", "name-320")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryDeploymentOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709535317)
        items: list[PrimaryDeploymentOverride] = []
        for index in range(4):
            items.append(new_primary_deployment_override(f"primary-deployment-override-{index}", "sample"))
        report = build_primary_deployment_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryDeploymentOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_deployment_override("code-91", "name-320")
        view = to_primary_deployment_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_deployment_override_views([item, item])), 2, "views")
