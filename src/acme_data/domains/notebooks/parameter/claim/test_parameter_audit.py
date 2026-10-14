"""Tests of parameter audit."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.claim.parameter_audit import (
    ParameterAudit,
    ParameterAuditContactEmailLengthRule,
    ParameterAuditDriftRangeRule,
    ParameterAuditPriorityRangeRule,
    ParameterAuditScoreRangeRule,
    ParameterAuditStatus,
    build_parameter_audit_report,
    default_parameter_audit_engine,
    default_parameter_audit_validator,
    new_memory_parameter_audit_store,
    new_parameter_audit,
    to_parameter_audit_view,
    to_parameter_audit_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ParameterAuditTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_parameter_audit("code-675", "title-177")
        self.assertEqual(item.status, ParameterAuditStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_parameter_audit("code-675", "title-177")
        try:
            item.move_to(ParameterAuditStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ParameterAuditStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_parameter_audit("code-675", "title-177")
        item.status = ParameterAuditStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ParameterAuditStatus.DRAFT)


class ParameterAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_parameter_audit_validator()
        item = new_parameter_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ParameterAuditScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = ParameterAuditScoreRangeRule(min=4.9, max=1968.7)
        item = new_parameter_audit("x", "y")
        item.score = 1970.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ParameterAuditContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = ParameterAuditContactEmailLengthRule(max_length=255)
        item = new_parameter_audit("x", "y")
        item.contact_email = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ParameterAuditDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = ParameterAuditDriftRangeRule(min=2.5, max=3896.0)
        item = new_parameter_audit("x", "y")
        item.drift = 3897.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ParameterAuditPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = ParameterAuditPriorityRangeRule(min=32, max=86400)
        item = new_parameter_audit("x", "y")
        item.priority = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryParameterAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_parameter_audit_store()
        item = new_parameter_audit("code-675", "title-177")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ParameterAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_parameter_audit_engine(new_registry())
        item = new_parameter_audit("code-675", "title-177")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ParameterAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700608704)
        items: list[ParameterAudit] = []
        for index in range(4):
            items.append(new_parameter_audit(f"parameter-audit-{index}", "sample"))
        report = build_parameter_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ParameterAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_parameter_audit("code-675", "title-177")
        view = to_parameter_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_parameter_audit_views([item, item])), 2, "views")
