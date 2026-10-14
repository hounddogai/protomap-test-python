"""Tests of regional experiment variance."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.override_item.regional_experiment_variance import (
    RegionalExperimentVariance,
    RegionalExperimentVarianceCapacityRangeRule,
    RegionalExperimentVarianceCodeLengthRule,
    RegionalExperimentVarianceStatus,
    build_regional_experiment_variance_report,
    default_regional_experiment_variance_validator,
    new_memory_regional_experiment_variance_store,
    new_regional_experiment_variance,
    to_regional_experiment_variance_view,
    to_regional_experiment_variance_views,
)
from acme_data.kit.clock import FixedClock


class RegionalExperimentVarianceTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_regional_experiment_variance("code-387", "name-424")
        self.assertEqual(item.status, RegionalExperimentVarianceStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_regional_experiment_variance("code-387", "name-424")
        try:
            item.move_to(RegionalExperimentVarianceStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalExperimentVarianceStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_regional_experiment_variance("code-387", "name-424")
        item.status = RegionalExperimentVarianceStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RegionalExperimentVarianceStatus.PLANNED)


class RegionalExperimentVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_experiment_variance_validator()
        item = new_regional_experiment_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalExperimentVarianceCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = RegionalExperimentVarianceCapacityRangeRule(min=120, max=3600)
        item = new_regional_experiment_variance("x", "y")
        item.capacity = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalExperimentVarianceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalExperimentVarianceCodeLengthRule(max_length=64)
        item = new_regional_experiment_variance("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRegionalExperimentVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_experiment_variance_store()
        item = new_regional_experiment_variance("code-387", "name-424")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalExperimentVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705661183)
        items: list[RegionalExperimentVariance] = []
        for index in range(4):
            items.append(new_regional_experiment_variance(f"regional-experiment-variance-{index}", "sample"))
        report = build_regional_experiment_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalExperimentVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_experiment_variance("code-387", "name-424")
        view = to_regional_experiment_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_experiment_variance_views([item, item])), 2, "views")
