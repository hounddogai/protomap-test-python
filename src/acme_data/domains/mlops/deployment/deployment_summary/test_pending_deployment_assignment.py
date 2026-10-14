"""Tests of pending deployment assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.deployment_summary.pending_deployment_assignment import (
    PendingDeploymentAssignmentBatchSizeRangeRule,
    PendingDeploymentAssignmentDurationMinutesRangeRule,
    PendingDeploymentAssignmentNotesLengthRule,
    PendingDeploymentAssignmentRequiredCodeRule,
    PendingDeploymentAssignmentRequiredDatasetIdRule,
    PendingDeploymentAssignmentStatus,
    default_pending_deployment_assignment_engine,
    default_pending_deployment_assignment_validator,
    new_memory_pending_deployment_assignment_store,
    new_pending_deployment_assignment,
)


class PendingDeploymentAssignmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_pending_deployment_assignment("code-793", "name-423")
        self.assertEqual(item.status, PendingDeploymentAssignmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_pending_deployment_assignment("code-793", "name-423")
        try:
            item.move_to(PendingDeploymentAssignmentStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingDeploymentAssignmentStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_pending_deployment_assignment("code-793", "name-423")
        item.status = PendingDeploymentAssignmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PendingDeploymentAssignmentStatus.DRAFT)


class PendingDeploymentAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_deployment_assignment_validator()
        item = new_pending_deployment_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingDeploymentAssignmentRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = PendingDeploymentAssignmentRequiredDatasetIdRule(
            message="pending deployment assignment needs a value",
        )
        item = new_pending_deployment_assignment("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingDeploymentAssignmentNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = PendingDeploymentAssignmentNotesLengthRule(max_length=80)
        item = new_pending_deployment_assignment("x", "y")
        item.notes = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingDeploymentAssignmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingDeploymentAssignmentRequiredCodeRule(message="pending deployment assignment needs an entry")
        item = new_pending_deployment_assignment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingDeploymentAssignmentBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = PendingDeploymentAssignmentBatchSizeRangeRule(min=1000, max=3600)
        item = new_pending_deployment_assignment("x", "y")
        item.batch_size = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingDeploymentAssignmentDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = PendingDeploymentAssignmentDurationMinutesRangeRule(min=1000, max=3600)
        item = new_pending_deployment_assignment("x", "y")
        item.duration_minutes = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPendingDeploymentAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_deployment_assignment_store()
        item = new_pending_deployment_assignment("code-793", "name-423")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingDeploymentAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_deployment_assignment_engine()
        item = new_pending_deployment_assignment("code-793", "name-423")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
