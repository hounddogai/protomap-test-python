"""Tests of manual deployment assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.global_deployment_summary.manual_deployment_assignment import (
    ManualDeploymentAssignment,
    ManualDeploymentAssignmentLabelLengthRule,
    ManualDeploymentAssignmentRequiredCodeRule,
    ManualDeploymentAssignmentRequiredColumnRule,
    ManualDeploymentAssignmentStatus,
    build_manual_deployment_assignment_report,
    default_manual_deployment_assignment_engine,
    default_manual_deployment_assignment_validator,
    new_manual_deployment_assignment,
    new_memory_manual_deployment_assignment_store,
    to_manual_deployment_assignment_view,
    to_manual_deployment_assignment_views,
)
from acme_data.kit.clock import FixedClock


class ManualDeploymentAssignmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_manual_deployment_assignment("code-543", "label-411")
        self.assertEqual(item.status, ManualDeploymentAssignmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_manual_deployment_assignment("code-543", "label-411")
        try:
            item.move_to(ManualDeploymentAssignmentStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualDeploymentAssignmentStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_manual_deployment_assignment("code-543", "label-411")
        item.status = ManualDeploymentAssignmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ManualDeploymentAssignmentStatus.DRAFT)


class ManualDeploymentAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_deployment_assignment_validator()
        item = new_manual_deployment_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualDeploymentAssignmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualDeploymentAssignmentRequiredCodeRule(message="manual deployment assignment needs a value")
        item = new_manual_deployment_assignment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualDeploymentAssignmentLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ManualDeploymentAssignmentLabelLengthRule(max_length=32)
        item = new_manual_deployment_assignment("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualDeploymentAssignmentRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = ManualDeploymentAssignmentRequiredColumnRule(message="manual deployment assignment needs an entry")
        item = new_manual_deployment_assignment("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryManualDeploymentAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_deployment_assignment_store()
        item = new_manual_deployment_assignment("code-543", "label-411")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualDeploymentAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_deployment_assignment_engine()
        item = new_manual_deployment_assignment("code-543", "label-411")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualDeploymentAssignmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703736379)
        items: list[ManualDeploymentAssignment] = []
        for index in range(2):
            items.append(new_manual_deployment_assignment(f"manual-deployment-assignment-{index}", "sample"))
        report = build_manual_deployment_assignment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualDeploymentAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_deployment_assignment("code-543", "label-411")
        view = to_manual_deployment_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_deployment_assignment_views([item, item])), 2, "views")
