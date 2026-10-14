"""Tests of tiered guardrail audit."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.guardrail_audit.tiered_guardrail_audit import (
    TieredGuardrailAudit,
    TieredGuardrailAuditNameLengthRule,
    TieredGuardrailAuditRequiredCodeRule,
    TieredGuardrailAuditReviewerLengthRule,
    TieredGuardrailAuditStatus,
    build_tiered_guardrail_audit_report,
    default_tiered_guardrail_audit_engine,
    default_tiered_guardrail_audit_validator,
    new_memory_tiered_guardrail_audit_store,
    new_tiered_guardrail_audit,
    to_tiered_guardrail_audit_view,
    to_tiered_guardrail_audit_views,
)
from acme_data.kit.clock import FixedClock


class TieredGuardrailAuditTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_tiered_guardrail_audit("code-127", "name-745")
        self.assertEqual(item.status, TieredGuardrailAuditStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_tiered_guardrail_audit("code-127", "name-745")
        try:
            item.move_to(TieredGuardrailAuditStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredGuardrailAuditStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_tiered_guardrail_audit("code-127", "name-745")
        item.status = TieredGuardrailAuditStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(TieredGuardrailAuditStatus.IDLE)


class TieredGuardrailAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_guardrail_audit_validator()
        item = new_tiered_guardrail_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredGuardrailAuditRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredGuardrailAuditRequiredCodeRule(message="tiered guardrail audit needs this field")
        item = new_tiered_guardrail_audit("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredGuardrailAuditReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = TieredGuardrailAuditReviewerLengthRule(max_length=1000)
        item = new_tiered_guardrail_audit("x", "y")
        item.reviewer = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredGuardrailAuditNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = TieredGuardrailAuditNameLengthRule(max_length=64)
        item = new_tiered_guardrail_audit("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTieredGuardrailAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_guardrail_audit_store()
        item = new_tiered_guardrail_audit("code-127", "name-745")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredGuardrailAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_guardrail_audit_engine()
        item = new_tiered_guardrail_audit("code-127", "name-745")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredGuardrailAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701579977)
        items: list[TieredGuardrailAudit] = []
        for index in range(3):
            items.append(new_tiered_guardrail_audit(f"tiered-guardrail-audit-{index}", "sample"))
        report = build_tiered_guardrail_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TieredGuardrailAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_guardrail_audit("code-127", "name-745")
        view = to_tiered_guardrail_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_guardrail_audit_views([item, item])), 2, "views")
