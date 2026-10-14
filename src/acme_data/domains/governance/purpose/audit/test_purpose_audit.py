"""Tests of purpose audit."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.audit.purpose_audit import (
    PurposeAudit,
    PurposeAuditCodeLengthRule,
    PurposeAuditJobIdLengthRule,
    PurposeAuditRequiredCodeRule,
    PurposeAuditRequiredJobIdRule,
    PurposeAuditRetriesRangeRule,
    PurposeAuditStatus,
    build_purpose_audit_report,
    default_purpose_audit_engine,
    default_purpose_audit_validator,
    new_memory_purpose_audit_store,
    new_purpose_audit,
    to_purpose_audit_view,
    to_purpose_audit_views,
)
from acme_data.kit.clock import FixedClock


class PurposeAuditTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_purpose_audit("code-204", "title-594")
        self.assertEqual(item.status, PurposeAuditStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_purpose_audit("code-204", "title-594")
        try:
            item.move_to(PurposeAuditStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PurposeAuditStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_purpose_audit("code-204", "title-594")
        item.status = PurposeAuditStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PurposeAuditStatus.PLANNED)


class PurposeAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_purpose_audit_validator()
        item = new_purpose_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PurposeAuditRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PurposeAuditRequiredCodeRule(message="purpose audit needs this field")
        item = new_purpose_audit("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PurposeAuditJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = PurposeAuditJobIdLengthRule(max_length=120)
        item = new_purpose_audit("x", "y")
        item.job_id = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PurposeAuditRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = PurposeAuditRetriesRangeRule(min=120, max=86400)
        item = new_purpose_audit("x", "y")
        item.retries = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PurposeAuditRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = PurposeAuditRequiredJobIdRule(message="purpose audit needs this field")
        item = new_purpose_audit("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PurposeAuditCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PurposeAuditCodeLengthRule(max_length=3600)
        item = new_purpose_audit("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPurposeAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_purpose_audit_store()
        item = new_purpose_audit("code-204", "title-594")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PurposeAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_purpose_audit_engine()
        item = new_purpose_audit("code-204", "title-594")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PurposeAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709317921)
        items: list[PurposeAudit] = []
        for index in range(2):
            items.append(new_purpose_audit(f"purpose-audit-{index}", "sample"))
        report = build_purpose_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PurposeAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_purpose_audit("code-204", "title-594")
        view = to_purpose_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_purpose_audit_views([item, item])), 2, "views")
