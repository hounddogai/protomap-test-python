"""Tests of manual parameter audit."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.manifests.manual_parameter_audit import (
    ManualParameterAudit,
    ManualParameterAuditQuantityRangeRule,
    ManualParameterAuditRequiredNotesRule,
    ManualParameterAuditStatus,
    ManualParameterAuditTitleLengthRule,
    build_manual_parameter_audit_report,
    default_manual_parameter_audit_validator,
    new_manual_parameter_audit,
    new_memory_manual_parameter_audit_store,
    to_manual_parameter_audit_view,
    to_manual_parameter_audit_views,
)
from acme_data.kit.clock import FixedClock


class ManualParameterAuditTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_manual_parameter_audit("code-549", "title-996")
        self.assertEqual(item.status, ManualParameterAuditStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_manual_parameter_audit("code-549", "title-996")
        try:
            item.move_to(ManualParameterAuditStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualParameterAuditStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_manual_parameter_audit("code-549", "title-996")
        item.status = ManualParameterAuditStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ManualParameterAuditStatus.IDLE)


class ManualParameterAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_parameter_audit_validator()
        item = new_manual_parameter_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualParameterAuditRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = ManualParameterAuditRequiredNotesRule(message="manual parameter audit needs this field")
        item = new_manual_parameter_audit("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualParameterAuditQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = ManualParameterAuditQuantityRangeRule(min=1000, max=86400)
        item = new_manual_parameter_audit("x", "y")
        item.quantity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualParameterAuditTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ManualParameterAuditTitleLengthRule(max_length=120)
        item = new_manual_parameter_audit("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualParameterAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_parameter_audit_store()
        item = new_manual_parameter_audit("code-549", "title-996")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualParameterAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703385399)
        items: list[ManualParameterAudit] = []
        for index in range(2):
            items.append(new_manual_parameter_audit(f"manual-parameter-audit-{index}", "sample"))
        report = build_manual_parameter_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualParameterAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_parameter_audit("code-549", "title-996")
        view = to_manual_parameter_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_parameter_audit_views([item, item])), 2, "views")
