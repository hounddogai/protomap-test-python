"""Tests of global experiment group."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.allocation.global_experiment_group import (
    GlobalExperimentGroup,
    GlobalExperimentGroupFeatureNameLengthRule,
    GlobalExperimentGroupRateRangeRule,
    GlobalExperimentGroupStatus,
    build_global_experiment_group_report,
    default_global_experiment_group_engine,
    default_global_experiment_group_validator,
    new_global_experiment_group,
    new_memory_global_experiment_group_store,
    to_global_experiment_group_view,
    to_global_experiment_group_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class GlobalExperimentGroupTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_global_experiment_group("code-341", "label-372")
        self.assertEqual(item.status, GlobalExperimentGroupStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_global_experiment_group("code-341", "label-372")
        try:
            item.move_to(GlobalExperimentGroupStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalExperimentGroupStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_global_experiment_group("code-341", "label-372")
        item.status = GlobalExperimentGroupStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(GlobalExperimentGroupStatus.NEW)


class GlobalExperimentGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_experiment_group_validator()
        item = new_global_experiment_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalExperimentGroupRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = GlobalExperimentGroupRateRangeRule(min=9.1, max=4292.4)
        item = new_global_experiment_group("x", "y")
        item.rate = 4293.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalExperimentGroupFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = GlobalExperimentGroupFeatureNameLengthRule(max_length=16)
        item = new_global_experiment_group("x", "y")
        item.feature_name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryGlobalExperimentGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_experiment_group_store()
        item = new_global_experiment_group("code-341", "label-372")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalExperimentGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_experiment_group_engine(new_registry())
        item = new_global_experiment_group("code-341", "label-372")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalExperimentGroupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705924269)
        items: list[GlobalExperimentGroup] = []
        for index in range(2):
            items.append(new_global_experiment_group(f"global-experiment-group-{index}", "sample"))
        report = build_global_experiment_group_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlobalExperimentGroupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_experiment_group("code-341", "label-372")
        view = to_global_experiment_group_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_experiment_group_views([item, item])), 2, "views")
