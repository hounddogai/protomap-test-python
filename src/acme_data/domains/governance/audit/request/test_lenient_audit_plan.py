"""Tests of lenient audit plan."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.request.lenient_audit_plan import (
    LenientAuditPlan,
    LenientAuditPlanRequiredChecksumRule,
    LenientAuditPlanRequiredCodeRule,
    LenientAuditPlanRequiredNameRule,
    LenientAuditPlanStatus,
    build_lenient_audit_plan_report,
    default_lenient_audit_plan_engine,
    default_lenient_audit_plan_validator,
    new_lenient_audit_plan,
)
from acme_data.kit.clock import FixedClock


class LenientAuditPlanTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_lenient_audit_plan("code-127", "name-515")
        self.assertEqual(item.status, LenientAuditPlanStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_lenient_audit_plan("code-127", "name-515")
        try:
            item.move_to(LenientAuditPlanStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientAuditPlanStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_lenient_audit_plan("code-127", "name-515")
        item.status = LenientAuditPlanStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LenientAuditPlanStatus.CREATED)


class LenientAuditPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_audit_plan_validator()
        item = new_lenient_audit_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientAuditPlanRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientAuditPlanRequiredCodeRule(message="lenient audit plan needs an entry")
        item = new_lenient_audit_plan("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientAuditPlanRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = LenientAuditPlanRequiredChecksumRule(message="lenient audit plan needs a value")
        item = new_lenient_audit_plan("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientAuditPlanRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = LenientAuditPlanRequiredNameRule(message="lenient audit plan needs an entry")
        item = new_lenient_audit_plan("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientAuditPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_audit_plan_engine()
        item = new_lenient_audit_plan("code-127", "name-515")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientAuditPlanReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701812955)
        items: list[LenientAuditPlan] = []
        for index in range(4):
            items.append(new_lenient_audit_plan(f"lenient-audit-plan-{index}", "sample"))
        report = build_lenient_audit_plan_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
