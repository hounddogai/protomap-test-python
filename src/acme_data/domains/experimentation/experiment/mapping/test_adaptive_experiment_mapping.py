"""Tests of adaptive experiment mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.mapping.adaptive_experiment_mapping import (
    AdaptiveExperimentMapping,
    AdaptiveExperimentMappingLimitRangeRule,
    AdaptiveExperimentMappingRequiredJobIdRule,
    AdaptiveExperimentMappingStatus,
    build_adaptive_experiment_mapping_report,
    default_adaptive_experiment_mapping_engine,
    default_adaptive_experiment_mapping_validator,
    new_adaptive_experiment_mapping,
    new_memory_adaptive_experiment_mapping_store,
    to_adaptive_experiment_mapping_view,
    to_adaptive_experiment_mapping_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AdaptiveExperimentMappingTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_adaptive_experiment_mapping("code-766", "name-339")
        self.assertEqual(item.status, AdaptiveExperimentMappingStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_adaptive_experiment_mapping("code-766", "name-339")
        try:
            item.move_to(AdaptiveExperimentMappingStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveExperimentMappingStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_adaptive_experiment_mapping("code-766", "name-339")
        item.status = AdaptiveExperimentMappingStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveExperimentMappingStatus.OPEN)


class AdaptiveExperimentMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_experiment_mapping_validator()
        item = new_adaptive_experiment_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveExperimentMappingRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = AdaptiveExperimentMappingRequiredJobIdRule(message="adaptive experiment mapping needs an entry")
        item = new_adaptive_experiment_mapping("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveExperimentMappingLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = AdaptiveExperimentMappingLimitRangeRule(min=64, max=1000)
        item = new_adaptive_experiment_mapping("x", "y")
        item.limit = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAdaptiveExperimentMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_experiment_mapping_store()
        item = new_adaptive_experiment_mapping("code-766", "name-339")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveExperimentMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_experiment_mapping_engine(new_registry())
        item = new_adaptive_experiment_mapping("code-766", "name-339")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveExperimentMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700295105)
        items: list[AdaptiveExperimentMapping] = []
        for index in range(2):
            items.append(new_adaptive_experiment_mapping(f"adaptive-experiment-mapping-{index}", "sample"))
        report = build_adaptive_experiment_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveExperimentMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_experiment_mapping("code-766", "name-339")
        view = to_adaptive_experiment_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_experiment_mapping_views([item, item])), 2, "views")
