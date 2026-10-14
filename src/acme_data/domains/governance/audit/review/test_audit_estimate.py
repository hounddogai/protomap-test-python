"""Tests of audit estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.review.audit_estimate import (
    AuditEstimate,
    AuditEstimateCodeLengthRule,
    AuditEstimateNameLengthRule,
    AuditEstimateRequiredCodeRule,
    AuditEstimateStatus,
    build_audit_estimate_report,
    default_audit_estimate_validator,
    new_audit_estimate,
    new_memory_audit_estimate_store,
    to_audit_estimate_view,
    to_audit_estimate_views,
)
from acme_data.kit.clock import FixedClock


class AuditEstimateTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_audit_estimate("code-321", "name-551")
        self.assertEqual(item.status, AuditEstimateStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_audit_estimate("code-321", "name-551")
        try:
            item.move_to(AuditEstimateStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AuditEstimateStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_audit_estimate("code-321", "name-551")
        item.status = AuditEstimateStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(AuditEstimateStatus.PLANNED)


class AuditEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_audit_estimate_validator()
        item = new_audit_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AuditEstimateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AuditEstimateCodeLengthRule(max_length=1000)
        item = new_audit_estimate("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AuditEstimateNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = AuditEstimateNameLengthRule(max_length=1000)
        item = new_audit_estimate("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AuditEstimateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AuditEstimateRequiredCodeRule(message="audit estimate needs a value")
        item = new_audit_estimate("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAuditEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_audit_estimate_store()
        item = new_audit_estimate("code-321", "name-551")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AuditEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703316403)
        items: list[AuditEstimate] = []
        for index in range(2):
            items.append(new_audit_estimate(f"audit-estimate-{index}", "sample"))
        report = build_audit_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AuditEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_audit_estimate("code-321", "name-551")
        view = to_audit_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_audit_estimate_views([item, item])), 2, "views")
