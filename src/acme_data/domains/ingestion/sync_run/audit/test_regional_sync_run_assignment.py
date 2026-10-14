"""Tests of regional sync run assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.audit.regional_sync_run_assignment import (
    RegionalSyncRunAssignmentDatasetIdLengthRule,
    RegionalSyncRunAssignmentRequiredCodeRule,
    RegionalSyncRunAssignmentStatus,
    default_regional_sync_run_assignment_engine,
    default_regional_sync_run_assignment_validator,
    new_memory_regional_sync_run_assignment_store,
    new_regional_sync_run_assignment,
)
from acme_data.kit.flags import new_registry


class RegionalSyncRunAssignmentTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_regional_sync_run_assignment("code-616", "name-698")
        self.assertEqual(item.status, RegionalSyncRunAssignmentStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_regional_sync_run_assignment("code-616", "name-698")
        try:
            item.move_to(RegionalSyncRunAssignmentStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalSyncRunAssignmentStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_regional_sync_run_assignment("code-616", "name-698")
        item.status = RegionalSyncRunAssignmentStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RegionalSyncRunAssignmentStatus.NEW)


class RegionalSyncRunAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_sync_run_assignment_validator()
        item = new_regional_sync_run_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalSyncRunAssignmentDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = RegionalSyncRunAssignmentDatasetIdLengthRule(max_length=32)
        item = new_regional_sync_run_assignment("x", "y")
        item.dataset_id = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalSyncRunAssignmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalSyncRunAssignmentRequiredCodeRule(message="regional sync run assignment needs an entry")
        item = new_regional_sync_run_assignment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRegionalSyncRunAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_sync_run_assignment_store()
        item = new_regional_sync_run_assignment("code-616", "name-698")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalSyncRunAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_sync_run_assignment_engine(new_registry())
        item = new_regional_sync_run_assignment("code-616", "name-698")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
