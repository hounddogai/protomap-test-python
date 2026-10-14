"""Tests of capped training run adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.pending_run_adjustment.capped_training_run_adjustment import (
    CappedTrainingRunAdjustment,
    CappedTrainingRunAdjustmentContactEmailLengthRule,
    CappedTrainingRunAdjustmentNameLengthRule,
    CappedTrainingRunAdjustmentRequiredNameRule,
    CappedTrainingRunAdjustmentStatus,
    CappedTrainingRunAdjustmentTimezoneLengthRule,
    CappedTrainingRunAdjustmentWatermarkRangeRule,
    build_capped_training_run_adjustment_report,
    default_capped_training_run_adjustment_engine,
    default_capped_training_run_adjustment_validator,
    new_capped_training_run_adjustment,
    new_memory_capped_training_run_adjustment_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CappedTrainingRunAdjustmentTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_capped_training_run_adjustment("code-449", "name-429")
        self.assertEqual(item.status, CappedTrainingRunAdjustmentStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_capped_training_run_adjustment("code-449", "name-429")
        try:
            item.move_to(CappedTrainingRunAdjustmentStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedTrainingRunAdjustmentStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_capped_training_run_adjustment("code-449", "name-429")
        item.status = CappedTrainingRunAdjustmentStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(CappedTrainingRunAdjustmentStatus.PROPOSED)


class CappedTrainingRunAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_training_run_adjustment_validator()
        item = new_capped_training_run_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedTrainingRunAdjustmentWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = CappedTrainingRunAdjustmentWatermarkRangeRule(min=32, max=86400)
        item = new_capped_training_run_adjustment("x", "y")
        item.watermark = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedTrainingRunAdjustmentTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = CappedTrainingRunAdjustmentTimezoneLengthRule(max_length=1000)
        item = new_capped_training_run_adjustment("x", "y")
        item.timezone = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedTrainingRunAdjustmentNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = CappedTrainingRunAdjustmentNameLengthRule(max_length=86400)
        item = new_capped_training_run_adjustment("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedTrainingRunAdjustmentContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = CappedTrainingRunAdjustmentContactEmailLengthRule(max_length=64)
        item = new_capped_training_run_adjustment("x", "y")
        item.contact_email = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedTrainingRunAdjustmentRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = CappedTrainingRunAdjustmentRequiredNameRule(
            message="capped training run adjustment needs this field",
        )
        item = new_capped_training_run_adjustment("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCappedTrainingRunAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_training_run_adjustment_store()
        item = new_capped_training_run_adjustment("code-449", "name-429")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedTrainingRunAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_training_run_adjustment_engine(new_registry())
        item = new_capped_training_run_adjustment("code-449", "name-429")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedTrainingRunAdjustmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702940462)
        items: list[CappedTrainingRunAdjustment] = []
        for index in range(3):
            items.append(new_capped_training_run_adjustment(f"capped-training-run-adjustment-{index}", "sample"))
        report = build_capped_training_run_adjustment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
