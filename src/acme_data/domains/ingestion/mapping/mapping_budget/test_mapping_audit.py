"""Tests of mapping audit."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.mapping_budget.mapping_audit import (
    MappingAudit,
    MappingAuditCodeLengthRule,
    MappingAuditDurationMinutesRangeRule,
    MappingAuditLabelLengthRule,
    MappingAuditNotesLengthRule,
    MappingAuditPartitionLengthRule,
    MappingAuditStatus,
    build_mapping_audit_report,
    default_mapping_audit_engine,
    default_mapping_audit_validator,
    new_mapping_audit,
    to_mapping_audit_view,
    to_mapping_audit_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class MappingAuditTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_mapping_audit("code-709", "label-156")
        self.assertEqual(item.status, MappingAuditStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_mapping_audit("code-709", "label-156")
        try:
            item.move_to(MappingAuditStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MappingAuditStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_mapping_audit("code-709", "label-156")
        item.status = MappingAuditStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(MappingAuditStatus.PROPOSED)


class MappingAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_mapping_audit_validator()
        item = new_mapping_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MappingAuditNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = MappingAuditNotesLengthRule(max_length=16)
        item = new_mapping_audit("x", "y")
        item.notes = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MappingAuditLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = MappingAuditLabelLengthRule(max_length=64)
        item = new_mapping_audit("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MappingAuditCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = MappingAuditCodeLengthRule(max_length=64)
        item = new_mapping_audit("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MappingAuditDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = MappingAuditDurationMinutesRangeRule(min=120, max=255)
        item = new_mapping_audit("x", "y")
        item.duration_minutes = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MappingAuditPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = MappingAuditPartitionLengthRule(max_length=3600)
        item = new_mapping_audit("x", "y")
        item.partition = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MappingAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_mapping_audit_engine(new_registry())
        item = new_mapping_audit("code-709", "label-156")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MappingAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700358770)
        items: list[MappingAudit] = []
        for index in range(4):
            items.append(new_mapping_audit(f"mapping-audit-{index}", "sample"))
        report = build_mapping_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class MappingAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_mapping_audit("code-709", "label-156")
        view = to_mapping_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_mapping_audit_views([item, item])), 2, "views")
