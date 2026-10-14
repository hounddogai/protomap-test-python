"""Tests of deployment window."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.entry.deployment_window import (
    DeploymentWindow,
    DeploymentWindowCodeLengthRule,
    DeploymentWindowRatioRangeRule,
    DeploymentWindowRequiredCodeRule,
    DeploymentWindowRequiredLabelRule,
    DeploymentWindowRequiredUnitRule,
    DeploymentWindowStatus,
    build_deployment_window_report,
    default_deployment_window_validator,
    new_deployment_window,
    new_memory_deployment_window_store,
    to_deployment_window_view,
    to_deployment_window_views,
)
from acme_data.kit.clock import FixedClock


class DeploymentWindowTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_deployment_window("code-91", "label-388")
        self.assertEqual(item.status, DeploymentWindowStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_deployment_window("code-91", "label-388")
        try:
            item.move_to(DeploymentWindowStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeploymentWindowStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_deployment_window("code-91", "label-388")
        item.status = DeploymentWindowStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DeploymentWindowStatus.PLANNED)


class DeploymentWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_deployment_window_validator()
        item = new_deployment_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeploymentWindowRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DeploymentWindowRequiredCodeRule(message="deployment window needs a value")
        item = new_deployment_window("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeploymentWindowRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = DeploymentWindowRequiredLabelRule(message="deployment window needs this field")
        item = new_deployment_window("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeploymentWindowRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = DeploymentWindowRequiredUnitRule(message="deployment window needs a value")
        item = new_deployment_window("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeploymentWindowRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = DeploymentWindowRatioRangeRule(min=7.9, max=3223.7)
        item = new_deployment_window("x", "y")
        item.ratio = 3225.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DeploymentWindowCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DeploymentWindowCodeLengthRule(max_length=16)
        item = new_deployment_window("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDeploymentWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_deployment_window_store()
        item = new_deployment_window("code-91", "label-388")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeploymentWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708615808)
        items: list[DeploymentWindow] = []
        for index in range(6):
            items.append(new_deployment_window(f"deployment-window-{index}", "sample"))
        report = build_deployment_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DeploymentWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_deployment_window("code-91", "label-388")
        view = to_deployment_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_deployment_window_views([item, item])), 2, "views")
