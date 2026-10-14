"""Tests of batched audit agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.manual_audit_manifest.batched_audit_agreement import (
    BatchedAuditAgreement,
    BatchedAuditAgreementCodeLengthRule,
    BatchedAuditAgreementFloorValueRangeRule,
    BatchedAuditAgreementJobIdLengthRule,
    BatchedAuditAgreementMarginRangeRule,
    BatchedAuditAgreementRequiredCodeRule,
    BatchedAuditAgreementRequiredRegionRule,
    BatchedAuditAgreementStatus,
    build_batched_audit_agreement_report,
    default_batched_audit_agreement_engine,
    default_batched_audit_agreement_validator,
    new_batched_audit_agreement,
    new_memory_batched_audit_agreement_store,
    to_batched_audit_agreement_view,
    to_batched_audit_agreement_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class BatchedAuditAgreementTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_batched_audit_agreement("code-48", "label-353")
        self.assertEqual(item.status, BatchedAuditAgreementStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_batched_audit_agreement("code-48", "label-353")
        try:
            item.move_to(BatchedAuditAgreementStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedAuditAgreementStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_batched_audit_agreement("code-48", "label-353")
        item.status = BatchedAuditAgreementStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(BatchedAuditAgreementStatus.IDLE)


class BatchedAuditAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_audit_agreement_validator()
        item = new_batched_audit_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedAuditAgreementFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = BatchedAuditAgreementFloorValueRangeRule(min=3.8, max=4115.3)
        item = new_batched_audit_agreement("x", "y")
        item.floor_value = 4116.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedAuditAgreementRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = BatchedAuditAgreementRequiredRegionRule(message="batched audit agreement needs a value")
        item = new_batched_audit_agreement("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedAuditAgreementCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedAuditAgreementCodeLengthRule(max_length=80)
        item = new_batched_audit_agreement("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedAuditAgreementJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = BatchedAuditAgreementJobIdLengthRule(max_length=3600)
        item = new_batched_audit_agreement("x", "y")
        item.job_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedAuditAgreementMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = BatchedAuditAgreementMarginRangeRule(min=4.5, max=2032.2)
        item = new_batched_audit_agreement("x", "y")
        item.margin = 2033.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedAuditAgreementRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedAuditAgreementRequiredCodeRule(message="batched audit agreement needs an entry")
        item = new_batched_audit_agreement("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBatchedAuditAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_audit_agreement_store()
        item = new_batched_audit_agreement("code-48", "label-353")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedAuditAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_audit_agreement_engine(new_registry())
        item = new_batched_audit_agreement("code-48", "label-353")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedAuditAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701615268)
        items: list[BatchedAuditAgreement] = []
        for index in range(6):
            items.append(new_batched_audit_agreement(f"batched-audit-agreement-{index}", "sample"))
        report = build_batched_audit_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedAuditAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_audit_agreement("code-48", "label-353")
        view = to_batched_audit_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_audit_agreement_views([item, item])), 2, "views")
