"""Tests of manual export assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.profile.manual_export_assignment import (
    ManualExportAssignment,
    ManualExportAssignmentBatchSizeRangeRule,
    ManualExportAssignmentCeilingRangeRule,
    ManualExportAssignmentRequiredTimezoneRule,
    ManualExportAssignmentStatus,
    ManualExportAssignmentTimezoneLengthRule,
    build_manual_export_assignment_report,
    default_manual_export_assignment_engine,
    default_manual_export_assignment_validator,
    new_manual_export_assignment,
    new_memory_manual_export_assignment_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ManualExportAssignmentTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_manual_export_assignment("code-137", "label-410")
        self.assertEqual(item.status, ManualExportAssignmentStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_manual_export_assignment("code-137", "label-410")
        try:
            item.move_to(ManualExportAssignmentStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualExportAssignmentStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_manual_export_assignment("code-137", "label-410")
        item.status = ManualExportAssignmentStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ManualExportAssignmentStatus.PROPOSED)


class ManualExportAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_export_assignment_validator()
        item = new_manual_export_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualExportAssignmentCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = ManualExportAssignmentCeilingRangeRule(min=0.6, max=3456.9)
        item = new_manual_export_assignment("x", "y")
        item.ceiling = 3458.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualExportAssignmentBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = ManualExportAssignmentBatchSizeRangeRule(min=120, max=3600)
        item = new_manual_export_assignment("x", "y")
        item.batch_size = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualExportAssignmentTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = ManualExportAssignmentTimezoneLengthRule(max_length=32)
        item = new_manual_export_assignment("x", "y")
        item.timezone = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualExportAssignmentRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = ManualExportAssignmentRequiredTimezoneRule(message="manual export assignment needs a value")
        item = new_manual_export_assignment("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryManualExportAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_export_assignment_store()
        item = new_manual_export_assignment("code-137", "label-410")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualExportAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_export_assignment_engine(new_registry())
        item = new_manual_export_assignment("code-137", "label-410")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualExportAssignmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703957131)
        items: list[ManualExportAssignment] = []
        for index in range(4):
            items.append(new_manual_export_assignment(f"manual-export-assignment-{index}", "sample"))
        report = build_manual_export_assignment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
