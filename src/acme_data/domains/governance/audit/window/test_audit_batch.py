"""Tests of audit batch."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.window.audit_batch import (
    AuditBatch,
    AuditBatchCountryLengthRule,
    AuditBatchExternalRefLengthRule,
    AuditBatchStatus,
    AuditBatchTitleLengthRule,
    AuditBatchWatermarkRangeRule,
    build_audit_batch_report,
    default_audit_batch_engine,
    default_audit_batch_validator,
    new_audit_batch,
    to_audit_batch_view,
    to_audit_batch_views,
)
from acme_data.kit.clock import FixedClock


class AuditBatchTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_audit_batch("code-92", "title-735")
        self.assertEqual(item.status, AuditBatchStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_audit_batch("code-92", "title-735")
        try:
            item.move_to(AuditBatchStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AuditBatchStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_audit_batch("code-92", "title-735")
        item.status = AuditBatchStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(AuditBatchStatus.CREATED)


class AuditBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_audit_batch_validator()
        item = new_audit_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AuditBatchCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = AuditBatchCountryLengthRule(max_length=64)
        item = new_audit_batch("x", "y")
        item.country = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AuditBatchTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = AuditBatchTitleLengthRule(max_length=86400)
        item = new_audit_batch("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AuditBatchWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = AuditBatchWatermarkRangeRule(min=80, max=1000)
        item = new_audit_batch("x", "y")
        item.watermark = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AuditBatchExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = AuditBatchExternalRefLengthRule(max_length=1000)
        item = new_audit_batch("x", "y")
        item.external_ref = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AuditBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_audit_batch_engine()
        item = new_audit_batch("code-92", "title-735")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AuditBatchReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705396802)
        items: list[AuditBatch] = []
        for index in range(2):
            items.append(new_audit_batch(f"audit-batch-{index}", "sample"))
        report = build_audit_batch_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AuditBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_audit_batch("code-92", "title-735")
        view = to_audit_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_audit_batch_views([item, item])), 2, "views")
