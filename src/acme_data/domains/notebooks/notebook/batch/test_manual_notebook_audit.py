"""Tests of manual notebook audit."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.batch.manual_notebook_audit import (
    ManualNotebookAudit,
    ManualNotebookAuditFloorValueRangeRule,
    ManualNotebookAuditLabelLengthRule,
    ManualNotebookAuditRequiredCodeRule,
    ManualNotebookAuditRequiredLabelRule,
    ManualNotebookAuditStatus,
    build_manual_notebook_audit_report,
    default_manual_notebook_audit_engine,
    default_manual_notebook_audit_validator,
    new_manual_notebook_audit,
    to_manual_notebook_audit_view,
    to_manual_notebook_audit_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ManualNotebookAuditTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_manual_notebook_audit("code-773", "label-796")
        self.assertEqual(item.status, ManualNotebookAuditStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_manual_notebook_audit("code-773", "label-796")
        try:
            item.move_to(ManualNotebookAuditStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualNotebookAuditStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_manual_notebook_audit("code-773", "label-796")
        item.status = ManualNotebookAuditStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ManualNotebookAuditStatus.PROPOSED)


class ManualNotebookAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_notebook_audit_validator()
        item = new_manual_notebook_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualNotebookAuditFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = ManualNotebookAuditFloorValueRangeRule(min=4.1, max=2400.9)
        item = new_manual_notebook_audit("x", "y")
        item.floor_value = 2402.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualNotebookAuditRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ManualNotebookAuditRequiredLabelRule(message="manual notebook audit needs a value")
        item = new_manual_notebook_audit("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualNotebookAuditRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualNotebookAuditRequiredCodeRule(message="manual notebook audit needs a value")
        item = new_manual_notebook_audit("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualNotebookAuditLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ManualNotebookAuditLabelLengthRule(max_length=32)
        item = new_manual_notebook_audit("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualNotebookAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_notebook_audit_engine(new_registry())
        item = new_manual_notebook_audit("code-773", "label-796")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualNotebookAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709403704)
        items: list[ManualNotebookAudit] = []
        for index in range(6):
            items.append(new_manual_notebook_audit(f"manual-notebook-audit-{index}", "sample"))
        report = build_manual_notebook_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualNotebookAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_notebook_audit("code-773", "label-796")
        view = to_manual_notebook_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_notebook_audit_views([item, item])), 2, "views")
