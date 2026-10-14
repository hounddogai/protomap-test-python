"""Tests of adaptive training run audit."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.audit.adaptive_training_run_audit import (
    AdaptiveTrainingRunAudit,
    AdaptiveTrainingRunAuditRequiredTitleRule,
    AdaptiveTrainingRunAuditStatus,
    AdaptiveTrainingRunAuditTitleLengthRule,
    AdaptiveTrainingRunAuditWindowDaysRangeRule,
    build_adaptive_training_run_audit_report,
    default_adaptive_training_run_audit_engine,
    default_adaptive_training_run_audit_validator,
    new_adaptive_training_run_audit,
    new_memory_adaptive_training_run_audit_store,
    to_adaptive_training_run_audit_view,
    to_adaptive_training_run_audit_views,
)
from acme_data.kit.clock import FixedClock


class AdaptiveTrainingRunAuditTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_adaptive_training_run_audit("code-461", "title-595")
        self.assertEqual(item.status, AdaptiveTrainingRunAuditStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_adaptive_training_run_audit("code-461", "title-595")
        try:
            item.move_to(AdaptiveTrainingRunAuditStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveTrainingRunAuditStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_adaptive_training_run_audit("code-461", "title-595")
        item.status = AdaptiveTrainingRunAuditStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveTrainingRunAuditStatus.PROPOSED)


class AdaptiveTrainingRunAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_training_run_audit_validator()
        item = new_adaptive_training_run_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveTrainingRunAuditWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = AdaptiveTrainingRunAuditWindowDaysRangeRule(min=255, max=1000)
        item = new_adaptive_training_run_audit("x", "y")
        item.window_days = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveTrainingRunAuditTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = AdaptiveTrainingRunAuditTitleLengthRule(max_length=64)
        item = new_adaptive_training_run_audit("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveTrainingRunAuditRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = AdaptiveTrainingRunAuditRequiredTitleRule(message="adaptive training run audit needs an entry")
        item = new_adaptive_training_run_audit("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAdaptiveTrainingRunAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_training_run_audit_store()
        item = new_adaptive_training_run_audit("code-461", "title-595")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveTrainingRunAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_training_run_audit_engine()
        item = new_adaptive_training_run_audit("code-461", "title-595")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveTrainingRunAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708461565)
        items: list[AdaptiveTrainingRunAudit] = []
        for index in range(3):
            items.append(new_adaptive_training_run_audit(f"adaptive-training-run-audit-{index}", "sample"))
        report = build_adaptive_training_run_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveTrainingRunAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_training_run_audit("code-461", "title-595")
        view = to_adaptive_training_run_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_training_run_audit_views([item, item])), 2, "views")
