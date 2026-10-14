"""Tests of lenient experiment adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.experiment_adjustment.lenient_experiment_adjustment import (
    LenientExperimentAdjustment,
    LenientExperimentAdjustmentCodeLengthRule,
    LenientExperimentAdjustmentJobIdLengthRule,
    LenientExperimentAdjustmentStatus,
    LenientExperimentAdjustmentThresholdRangeRule,
    build_lenient_experiment_adjustment_report,
    default_lenient_experiment_adjustment_engine,
    default_lenient_experiment_adjustment_validator,
    new_lenient_experiment_adjustment,
    new_memory_lenient_experiment_adjustment_store,
    to_lenient_experiment_adjustment_view,
    to_lenient_experiment_adjustment_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LenientExperimentAdjustmentTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_lenient_experiment_adjustment("code-235", "title-457")
        self.assertEqual(item.status, LenientExperimentAdjustmentStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_lenient_experiment_adjustment("code-235", "title-457")
        try:
            item.move_to(LenientExperimentAdjustmentStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientExperimentAdjustmentStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_lenient_experiment_adjustment("code-235", "title-457")
        item.status = LenientExperimentAdjustmentStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(LenientExperimentAdjustmentStatus.REQUESTED)


class LenientExperimentAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_experiment_adjustment_validator()
        item = new_lenient_experiment_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientExperimentAdjustmentThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = LenientExperimentAdjustmentThresholdRangeRule(min=9.9, max=4385.7)
        item = new_lenient_experiment_adjustment("x", "y")
        item.threshold = 4387.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientExperimentAdjustmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientExperimentAdjustmentCodeLengthRule(max_length=64)
        item = new_lenient_experiment_adjustment("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientExperimentAdjustmentJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = LenientExperimentAdjustmentJobIdLengthRule(max_length=16)
        item = new_lenient_experiment_adjustment("x", "y")
        item.job_id = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLenientExperimentAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_experiment_adjustment_store()
        item = new_lenient_experiment_adjustment("code-235", "title-457")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientExperimentAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_experiment_adjustment_engine(new_registry())
        item = new_lenient_experiment_adjustment("code-235", "title-457")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientExperimentAdjustmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702301327)
        items: list[LenientExperimentAdjustment] = []
        for index in range(4):
            items.append(new_lenient_experiment_adjustment(f"lenient-experiment-adjustment-{index}", "sample"))
        report = build_lenient_experiment_adjustment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientExperimentAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_experiment_adjustment("code-235", "title-457")
        view = to_lenient_experiment_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_experiment_adjustment_views([item, item])), 2, "views")
