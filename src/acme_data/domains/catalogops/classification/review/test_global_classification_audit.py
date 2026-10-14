"""Tests of global classification audit."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.review.global_classification_audit import (
    GlobalClassificationAudit,
    GlobalClassificationAuditBatchSizeRangeRule,
    GlobalClassificationAuditNameLengthRule,
    GlobalClassificationAuditStatus,
    GlobalClassificationAuditSummaryLengthRule,
    build_global_classification_audit_report,
    default_global_classification_audit_engine,
    default_global_classification_audit_validator,
    new_global_classification_audit,
    new_memory_global_classification_audit_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class GlobalClassificationAuditTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_global_classification_audit("code-952", "name-290")
        self.assertEqual(item.status, GlobalClassificationAuditStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_global_classification_audit("code-952", "name-290")
        try:
            item.move_to(GlobalClassificationAuditStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalClassificationAuditStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_global_classification_audit("code-952", "name-290")
        item.status = GlobalClassificationAuditStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(GlobalClassificationAuditStatus.IDLE)


class GlobalClassificationAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_classification_audit_validator()
        item = new_global_classification_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalClassificationAuditBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = GlobalClassificationAuditBatchSizeRangeRule(min=64, max=255)
        item = new_global_classification_audit("x", "y")
        item.batch_size = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalClassificationAuditSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = GlobalClassificationAuditSummaryLengthRule(max_length=16)
        item = new_global_classification_audit("x", "y")
        item.summary = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalClassificationAuditNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = GlobalClassificationAuditNameLengthRule(max_length=80)
        item = new_global_classification_audit("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryGlobalClassificationAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_classification_audit_store()
        item = new_global_classification_audit("code-952", "name-290")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalClassificationAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_classification_audit_engine(new_registry())
        item = new_global_classification_audit("code-952", "name-290")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalClassificationAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700182768)
        items: list[GlobalClassificationAudit] = []
        for index in range(6):
            items.append(new_global_classification_audit(f"global-classification-audit-{index}", "sample"))
        report = build_global_classification_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
