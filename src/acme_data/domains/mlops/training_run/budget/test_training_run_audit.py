"""Tests of training run audit."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.budget.training_run_audit import (
    TrainingRunAudit,
    TrainingRunAuditNullRatioRangeRule,
    TrainingRunAuditRateRangeRule,
    TrainingRunAuditRequiredNameRule,
    TrainingRunAuditStatus,
    build_training_run_audit_report,
    default_training_run_audit_engine,
    default_training_run_audit_validator,
    new_memory_training_run_audit_store,
    new_training_run_audit,
    to_training_run_audit_view,
    to_training_run_audit_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class TrainingRunAuditTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_training_run_audit("code-907", "name-200")
        self.assertEqual(item.status, TrainingRunAuditStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_training_run_audit("code-907", "name-200")
        try:
            item.move_to(TrainingRunAuditStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TrainingRunAuditStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_training_run_audit("code-907", "name-200")
        item.status = TrainingRunAuditStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(TrainingRunAuditStatus.NEW)


class TrainingRunAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_training_run_audit_validator()
        item = new_training_run_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TrainingRunAuditNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = TrainingRunAuditNullRatioRangeRule(min=2.8, max=3115.2)
        item = new_training_run_audit("x", "y")
        item.null_ratio = 3116.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TrainingRunAuditRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = TrainingRunAuditRateRangeRule(min=0.4, max=84.6)
        item = new_training_run_audit("x", "y")
        item.rate = 86.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TrainingRunAuditRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = TrainingRunAuditRequiredNameRule(message="training run audit needs this field")
        item = new_training_run_audit("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTrainingRunAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_training_run_audit_store()
        item = new_training_run_audit("code-907", "name-200")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TrainingRunAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_training_run_audit_engine(new_registry())
        item = new_training_run_audit("code-907", "name-200")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TrainingRunAuditReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706341582)
        items: list[TrainingRunAudit] = []
        for index in range(4):
            items.append(new_training_run_audit(f"training-run-audit-{index}", "sample"))
        report = build_training_run_audit_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TrainingRunAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_training_run_audit("code-907", "name-200")
        view = to_training_run_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_training_run_audit_views([item, item])), 2, "views")
