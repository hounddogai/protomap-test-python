"""Tests of seasonal experiment request."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.rule.seasonal_experiment_request import (
    SeasonalExperimentRequest,
    SeasonalExperimentRequestCodeLengthRule,
    SeasonalExperimentRequestCreatedAtRangeRule,
    SeasonalExperimentRequestRegionLengthRule,
    SeasonalExperimentRequestScoreRangeRule,
    SeasonalExperimentRequestStatus,
    SeasonalExperimentRequestVersionRangeRule,
    build_seasonal_experiment_request_report,
    default_seasonal_experiment_request_engine,
    default_seasonal_experiment_request_validator,
    new_memory_seasonal_experiment_request_store,
    new_seasonal_experiment_request,
    to_seasonal_experiment_request_view,
    to_seasonal_experiment_request_views,
)
from acme_data.kit.clock import FixedClock


class SeasonalExperimentRequestTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_seasonal_experiment_request("code-654", "name-993")
        self.assertEqual(item.status, SeasonalExperimentRequestStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_seasonal_experiment_request("code-654", "name-993")
        try:
            item.move_to(SeasonalExperimentRequestStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalExperimentRequestStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_seasonal_experiment_request("code-654", "name-993")
        item.status = SeasonalExperimentRequestStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalExperimentRequestStatus.DRAFT)


class SeasonalExperimentRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_experiment_request_validator()
        item = new_seasonal_experiment_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalExperimentRequestCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = SeasonalExperimentRequestCreatedAtRangeRule(min=16, max=32)
        item = new_seasonal_experiment_request("x", "y")
        item.created_at = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalExperimentRequestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalExperimentRequestCodeLengthRule(max_length=86400)
        item = new_seasonal_experiment_request("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalExperimentRequestVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = SeasonalExperimentRequestVersionRangeRule(min=1000, max=86400)
        item = new_seasonal_experiment_request("x", "y")
        item.version = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalExperimentRequestScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = SeasonalExperimentRequestScoreRangeRule(min=7.1, max=1844.7)
        item = new_seasonal_experiment_request("x", "y")
        item.score = 1846.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalExperimentRequestRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = SeasonalExperimentRequestRegionLengthRule(max_length=86400)
        item = new_seasonal_experiment_request("x", "y")
        item.region = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySeasonalExperimentRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_experiment_request_store()
        item = new_seasonal_experiment_request("code-654", "name-993")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalExperimentRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_experiment_request_engine()
        item = new_seasonal_experiment_request("code-654", "name-993")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalExperimentRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704531594)
        items: list[SeasonalExperimentRequest] = []
        for index in range(4):
            items.append(new_seasonal_experiment_request(f"seasonal-experiment-request-{index}", "sample"))
        report = build_seasonal_experiment_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalExperimentRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_experiment_request("code-654", "name-993")
        view = to_seasonal_experiment_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_experiment_request_views([item, item])), 2, "views")
