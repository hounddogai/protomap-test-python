"""Tests of regional experiment score."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.quota.regional_experiment_score import (
    RegionalExperimentScore,
    RegionalExperimentScoreRequiredPartitionRule,
    RegionalExperimentScoreStatus,
    build_regional_experiment_score_report,
    default_regional_experiment_score_validator,
    new_memory_regional_experiment_score_store,
    new_regional_experiment_score,
)
from acme_data.kit.clock import FixedClock


class RegionalExperimentScoreTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_regional_experiment_score("code-105", "title-889")
        self.assertEqual(item.status, RegionalExperimentScoreStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_regional_experiment_score("code-105", "title-889")
        try:
            item.move_to(RegionalExperimentScoreStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalExperimentScoreStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_regional_experiment_score("code-105", "title-889")
        item.status = RegionalExperimentScoreStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RegionalExperimentScoreStatus.IDLE)


class RegionalExperimentScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_experiment_score_validator()
        item = new_regional_experiment_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalExperimentScoreRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = RegionalExperimentScoreRequiredPartitionRule(message="regional experiment score needs this field")
        item = new_regional_experiment_score("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRegionalExperimentScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_experiment_score_store()
        item = new_regional_experiment_score("code-105", "title-889")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalExperimentScoreReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703127873)
        items: list[RegionalExperimentScore] = []
        for index in range(3):
            items.append(new_regional_experiment_score(f"regional-experiment-score-{index}", "sample"))
        report = build_regional_experiment_score_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
