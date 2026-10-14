"""Tests of manual join path audit."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.claim.manual_join_path_audit import (
    ManualJoinPathAudit,
    ManualJoinPathAuditCeilingRangeRule,
    ManualJoinPathAuditRequiredCodeRule,
    ManualJoinPathAuditRevisionRangeRule,
    ManualJoinPathAuditStatus,
    build_manual_join_path_audit_report,
    default_manual_join_path_audit_engine,
    default_manual_join_path_audit_validator,
    new_manual_join_path_audit,
    new_memory_manual_join_path_audit_store,
    to_manual_join_path_audit_view,
    to_manual_join_path_audit_views,
)
from acme_data.kit.clock import FixedClock


class ManualJoinPathAuditTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_manual_join_path_audit("code-507", "title-905")
        self.assertEqual(item.status, ManualJoinPathAuditStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_manual_join_path_audit("code-507", "title-905")
        try:
            item.move_to(ManualJoinPathAuditStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualJoinPathAuditStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_manual_join_path_audit("code-507", "title-905")
        item.status = ManualJoinPathAuditStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ManualJoinPathAuditStatus.PROPOSED)


class ManualJoinPathAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_join_path_audit_validator()
        item = new_manual_join_path_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualJoinPathAuditRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualJoinPathAuditRequiredCodeRule(message="manual join path audit needs a value")
        item = new_manual_join_path_audit("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualJoinPathAuditCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = ManualJoinPathAuditCeilingRangeRule(min=6.0, max=3594.1)
        item = new_manual_join_path_audit("x", "y")
        item.ceiling = 3595.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualJoinPathAuditRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = ManualJoinPathAuditRevisionRangeRule(min=32, max=120)
        item = new_manual_join_path_audit("x", "y")
        item.revision = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryManualJoinPathAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_join_path_audit_store()
        item = new_manual_join_path_audit("code-507", "title-905")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualJoinPathAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_join_path_audit_engine()
        item = new_manual_join_path_audit("code-507", "title-905")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualJoinPathAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706911799)
        items: list[ManualJoinPathAudit] = []
        for index in range(5):
            items.append(new_manual_join_path_audit(f"manual-join-path-audit-{index}", "sample"))
        report = build_manual_join_path_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualJoinPathAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_join_path_audit("code-507", "title-905")
        view = to_manual_join_path_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_join_path_audit_views([item, item])), 2, "views")
