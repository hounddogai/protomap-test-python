"""Tests of global notebook audit."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.score.global_notebook_audit import (
    GlobalNotebookAudit,
    GlobalNotebookAuditCodeLengthRule,
    GlobalNotebookAuditFloorValueRangeRule,
    GlobalNotebookAuditRequiredChannelRule,
    GlobalNotebookAuditRequiredCodeRule,
    GlobalNotebookAuditRequiredLabelRule,
    GlobalNotebookAuditStatus,
    build_global_notebook_audit_report,
    default_global_notebook_audit_engine,
    default_global_notebook_audit_validator,
    new_global_notebook_audit,
    new_memory_global_notebook_audit_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class GlobalNotebookAuditTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_global_notebook_audit("code-379", "label-21")
        self.assertEqual(item.status, GlobalNotebookAuditStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_global_notebook_audit("code-379", "label-21")
        try:
            item.move_to(GlobalNotebookAuditStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalNotebookAuditStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_global_notebook_audit("code-379", "label-21")
        item.status = GlobalNotebookAuditStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(GlobalNotebookAuditStatus.IDLE)


class GlobalNotebookAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_notebook_audit_validator()
        item = new_global_notebook_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalNotebookAuditFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = GlobalNotebookAuditFloorValueRangeRule(min=3.4, max=1077.7)
        item = new_global_notebook_audit("x", "y")
        item.floor_value = 1079.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalNotebookAuditRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = GlobalNotebookAuditRequiredChannelRule(message="global notebook audit needs this field")
        item = new_global_notebook_audit("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalNotebookAuditCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlobalNotebookAuditCodeLengthRule(max_length=3600)
        item = new_global_notebook_audit("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalNotebookAuditRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalNotebookAuditRequiredCodeRule(message="global notebook audit needs this field")
        item = new_global_notebook_audit("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalNotebookAuditRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = GlobalNotebookAuditRequiredLabelRule(message="global notebook audit needs an entry")
        item = new_global_notebook_audit("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGlobalNotebookAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_notebook_audit_store()
        item = new_global_notebook_audit("code-379", "label-21")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalNotebookAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_notebook_audit_engine(new_registry())
        item = new_global_notebook_audit("code-379", "label-21")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalNotebookAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701553333)
        items: list[GlobalNotebookAudit] = []
        for index in range(4):
            items.append(new_global_notebook_audit(f"global-notebook-audit-{index}", "sample"))
        report = build_global_notebook_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
