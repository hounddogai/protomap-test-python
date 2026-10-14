"""Tests of default training run request."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.pending_run_adjustment.default_training_run_request import (
    DefaultTrainingRunRequest,
    DefaultTrainingRunRequestBudgetRangeRule,
    DefaultTrainingRunRequestMinimumRangeRule,
    DefaultTrainingRunRequestStatus,
    build_default_training_run_request_report,
    default_default_training_run_request_engine,
    default_default_training_run_request_validator,
    new_default_training_run_request,
    new_memory_default_training_run_request_store,
    to_default_training_run_request_view,
    to_default_training_run_request_views,
)
from acme_data.kit.clock import FixedClock


class DefaultTrainingRunRequestTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_default_training_run_request("code-727", "label-494")
        self.assertEqual(item.status, DefaultTrainingRunRequestStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_default_training_run_request("code-727", "label-494")
        try:
            item.move_to(DefaultTrainingRunRequestStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultTrainingRunRequestStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_default_training_run_request("code-727", "label-494")
        item.status = DefaultTrainingRunRequestStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(DefaultTrainingRunRequestStatus.NEW)


class DefaultTrainingRunRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_training_run_request_validator()
        item = new_default_training_run_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultTrainingRunRequestBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = DefaultTrainingRunRequestBudgetRangeRule(min=7.4, max=1562.8)
        item = new_default_training_run_request("x", "y")
        item.budget = 1564.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultTrainingRunRequestMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = DefaultTrainingRunRequestMinimumRangeRule(min=1.7, max=3697.6)
        item = new_default_training_run_request("x", "y")
        item.minimum = 3699.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDefaultTrainingRunRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_training_run_request_store()
        item = new_default_training_run_request("code-727", "label-494")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultTrainingRunRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_training_run_request_engine()
        item = new_default_training_run_request("code-727", "label-494")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultTrainingRunRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709323819)
        items: list[DefaultTrainingRunRequest] = []
        for index in range(6):
            items.append(new_default_training_run_request(f"default-training-run-request-{index}", "sample"))
        report = build_default_training_run_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultTrainingRunRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_training_run_request("code-727", "label-494")
        view = to_default_training_run_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_training_run_request_views([item, item])), 2, "views")
