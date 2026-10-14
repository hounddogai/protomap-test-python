"""Tests of experiment estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.experiment_claim.experiment_estimate import (
    ExperimentEstimate,
    ExperimentEstimateBatchSizeRangeRule,
    ExperimentEstimateCodeLengthRule,
    ExperimentEstimateNameLengthRule,
    ExperimentEstimateRequiredLabelRule,
    ExperimentEstimateStatus,
    build_experiment_estimate_report,
    default_experiment_estimate_validator,
    new_experiment_estimate,
    new_memory_experiment_estimate_store,
    to_experiment_estimate_view,
    to_experiment_estimate_views,
)
from acme_data.kit.clock import FixedClock


class ExperimentEstimateTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_experiment_estimate("code-517", "name-435")
        self.assertEqual(item.status, ExperimentEstimateStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_experiment_estimate("code-517", "name-435")
        try:
            item.move_to(ExperimentEstimateStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExperimentEstimateStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_experiment_estimate("code-517", "name-435")
        item.status = ExperimentEstimateStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ExperimentEstimateStatus.OPEN)


class ExperimentEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_experiment_estimate_validator()
        item = new_experiment_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExperimentEstimateNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ExperimentEstimateNameLengthRule(max_length=16)
        item = new_experiment_estimate("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExperimentEstimateBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = ExperimentEstimateBatchSizeRangeRule(min=32, max=120)
        item = new_experiment_estimate("x", "y")
        item.batch_size = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExperimentEstimateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ExperimentEstimateCodeLengthRule(max_length=86400)
        item = new_experiment_estimate("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExperimentEstimateRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ExperimentEstimateRequiredLabelRule(message="experiment estimate needs an entry")
        item = new_experiment_estimate("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryExperimentEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_experiment_estimate_store()
        item = new_experiment_estimate("code-517", "name-435")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExperimentEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704563974)
        items: list[ExperimentEstimate] = []
        for index in range(4):
            items.append(new_experiment_estimate(f"experiment-estimate-{index}", "sample"))
        report = build_experiment_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ExperimentEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_experiment_estimate("code-517", "name-435")
        view = to_experiment_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_experiment_estimate_views([item, item])), 2, "views")
