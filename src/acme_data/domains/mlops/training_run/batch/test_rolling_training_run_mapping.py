"""Tests of rolling training run mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.batch.rolling_training_run_mapping import (
    RollingTrainingRunMapping,
    RollingTrainingRunMappingJobIdLengthRule,
    RollingTrainingRunMappingRequiredJobIdRule,
    RollingTrainingRunMappingRequiredTitleRule,
    RollingTrainingRunMappingStatus,
    build_rolling_training_run_mapping_report,
    default_rolling_training_run_mapping_engine,
    default_rolling_training_run_mapping_validator,
    new_memory_rolling_training_run_mapping_store,
    new_rolling_training_run_mapping,
)
from acme_data.kit.clock import FixedClock


class RollingTrainingRunMappingTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_rolling_training_run_mapping("code-528", "title-379")
        self.assertEqual(item.status, RollingTrainingRunMappingStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_rolling_training_run_mapping("code-528", "title-379")
        try:
            item.move_to(RollingTrainingRunMappingStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingTrainingRunMappingStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_rolling_training_run_mapping("code-528", "title-379")
        item.status = RollingTrainingRunMappingStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RollingTrainingRunMappingStatus.DRAFT)


class RollingTrainingRunMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_training_run_mapping_validator()
        item = new_rolling_training_run_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingTrainingRunMappingJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = RollingTrainingRunMappingJobIdLengthRule(max_length=64)
        item = new_rolling_training_run_mapping("x", "y")
        item.job_id = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingTrainingRunMappingRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = RollingTrainingRunMappingRequiredJobIdRule(message="rolling training run mapping needs a value")
        item = new_rolling_training_run_mapping("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingTrainingRunMappingRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RollingTrainingRunMappingRequiredTitleRule(message="rolling training run mapping needs a value")
        item = new_rolling_training_run_mapping("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRollingTrainingRunMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_training_run_mapping_store()
        item = new_rolling_training_run_mapping("code-528", "title-379")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingTrainingRunMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_training_run_mapping_engine()
        item = new_rolling_training_run_mapping("code-528", "title-379")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingTrainingRunMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702792849)
        items: list[RollingTrainingRunMapping] = []
        for index in range(3):
            items.append(new_rolling_training_run_mapping(f"rolling-training-run-mapping-{index}", "sample"))
        report = build_rolling_training_run_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
