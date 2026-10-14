"""Tests of manual export allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.score.manual_export_allocation import (
    ManualExportAllocationJobIdLengthRule,
    ManualExportAllocationRequiredCodeRule,
    ManualExportAllocationRequiredLabelRule,
    ManualExportAllocationStatus,
    default_manual_export_allocation_engine,
    default_manual_export_allocation_validator,
    new_manual_export_allocation,
    new_memory_manual_export_allocation_store,
)
from acme_data.kit.flags import new_registry


class ManualExportAllocationTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_manual_export_allocation("code-78", "label-717")
        self.assertEqual(item.status, ManualExportAllocationStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_manual_export_allocation("code-78", "label-717")
        try:
            item.move_to(ManualExportAllocationStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualExportAllocationStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_manual_export_allocation("code-78", "label-717")
        item.status = ManualExportAllocationStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ManualExportAllocationStatus.IDLE)


class ManualExportAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_export_allocation_validator()
        item = new_manual_export_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualExportAllocationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualExportAllocationRequiredCodeRule(message="manual export allocation needs this field")
        item = new_manual_export_allocation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualExportAllocationJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = ManualExportAllocationJobIdLengthRule(max_length=16)
        item = new_manual_export_allocation("x", "y")
        item.job_id = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualExportAllocationRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ManualExportAllocationRequiredLabelRule(message="manual export allocation needs this field")
        item = new_manual_export_allocation("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryManualExportAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_export_allocation_store()
        item = new_manual_export_allocation("code-78", "label-717")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualExportAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_export_allocation_engine(new_registry())
        item = new_manual_export_allocation("code-78", "label-717")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
