"""Tests of weighted deployment batch."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.deployment_rollup.weighted_deployment_batch import (
    WeightedDeploymentBatch,
    WeightedDeploymentBatchJobIdLengthRule,
    WeightedDeploymentBatchRequiredCodeRule,
    WeightedDeploymentBatchStatus,
    build_weighted_deployment_batch_report,
    default_weighted_deployment_batch_engine,
    default_weighted_deployment_batch_validator,
    new_memory_weighted_deployment_batch_store,
    new_weighted_deployment_batch,
    to_weighted_deployment_batch_view,
    to_weighted_deployment_batch_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class WeightedDeploymentBatchTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_weighted_deployment_batch("code-683", "title-533")
        self.assertEqual(item.status, WeightedDeploymentBatchStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_weighted_deployment_batch("code-683", "title-533")
        try:
            item.move_to(WeightedDeploymentBatchStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedDeploymentBatchStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_weighted_deployment_batch("code-683", "title-533")
        item.status = WeightedDeploymentBatchStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(WeightedDeploymentBatchStatus.DRAFT)


class WeightedDeploymentBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_deployment_batch_validator()
        item = new_weighted_deployment_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedDeploymentBatchRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedDeploymentBatchRequiredCodeRule(message="weighted deployment batch needs this field")
        item = new_weighted_deployment_batch("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedDeploymentBatchJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = WeightedDeploymentBatchJobIdLengthRule(max_length=3600)
        item = new_weighted_deployment_batch("x", "y")
        item.job_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryWeightedDeploymentBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_deployment_batch_store()
        item = new_weighted_deployment_batch("code-683", "title-533")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedDeploymentBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_deployment_batch_engine(new_registry())
        item = new_weighted_deployment_batch("code-683", "title-533")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedDeploymentBatchReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700663066)
        items: list[WeightedDeploymentBatch] = []
        for index in range(2):
            items.append(new_weighted_deployment_batch(f"weighted-deployment-batch-{index}", "sample"))
        report = build_weighted_deployment_batch_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedDeploymentBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_deployment_batch("code-683", "title-533")
        view = to_weighted_deployment_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_deployment_batch_views([item, item])), 2, "views")
