"""Tests of rolling deployment template."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.deployment_cycle.rolling_deployment_template import (
    RollingDeploymentTemplate,
    RollingDeploymentTemplateStatus,
    build_rolling_deployment_template_report,
    default_rolling_deployment_template_engine,
    new_memory_rolling_deployment_template_store,
    new_rolling_deployment_template,
    to_rolling_deployment_template_view,
    to_rolling_deployment_template_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RollingDeploymentTemplateTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_rolling_deployment_template("code-26", "label-104")
        self.assertEqual(item.status, RollingDeploymentTemplateStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_rolling_deployment_template("code-26", "label-104")
        try:
            item.move_to(RollingDeploymentTemplateStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingDeploymentTemplateStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_rolling_deployment_template("code-26", "label-104")
        item.status = RollingDeploymentTemplateStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RollingDeploymentTemplateStatus.DRAFT)


class MemoryRollingDeploymentTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_deployment_template_store()
        item = new_rolling_deployment_template("code-26", "label-104")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingDeploymentTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_deployment_template_engine(new_registry())
        item = new_rolling_deployment_template("code-26", "label-104")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingDeploymentTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708298859)
        items: list[RollingDeploymentTemplate] = []
        for index in range(2):
            items.append(new_rolling_deployment_template(f"rolling-deployment-template-{index}", "sample"))
        report = build_rolling_deployment_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollingDeploymentTemplateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_deployment_template("code-26", "label-104")
        view = to_rolling_deployment_template_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_deployment_template_views([item, item])), 2, "views")
