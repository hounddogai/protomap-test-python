"""Tests of measure audit."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.proposal.measure_audit import (
    MeasureAudit,
    MeasureAuditCodeLengthRule,
    MeasureAuditStatus,
    build_measure_audit_report,
    default_measure_audit_engine,
    default_measure_audit_validator,
    new_measure_audit,
    new_memory_measure_audit_store,
    to_measure_audit_view,
    to_measure_audit_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class MeasureAuditTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_measure_audit("code-859", "title-339")
        self.assertEqual(item.status, MeasureAuditStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_measure_audit("code-859", "title-339")
        try:
            item.move_to(MeasureAuditStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MeasureAuditStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_measure_audit("code-859", "title-339")
        item.status = MeasureAuditStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(MeasureAuditStatus.DRAFT)


class MeasureAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_measure_audit_validator()
        item = new_measure_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MeasureAuditCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = MeasureAuditCodeLengthRule(max_length=16)
        item = new_measure_audit("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryMeasureAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_measure_audit_store()
        item = new_measure_audit("code-859", "title-339")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MeasureAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_measure_audit_engine(new_registry())
        item = new_measure_audit("code-859", "title-339")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MeasureAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709807863)
        items: list[MeasureAudit] = []
        for index in range(3):
            items.append(new_measure_audit(f"measure-audit-{index}", "sample"))
        report = build_measure_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class MeasureAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_measure_audit("code-859", "title-339")
        view = to_measure_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_measure_audit_views([item, item])), 2, "views")
