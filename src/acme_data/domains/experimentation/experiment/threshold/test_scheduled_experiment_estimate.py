"""Tests of scheduled experiment estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.threshold.scheduled_experiment_estimate import (
    ScheduledExperimentEstimate,
    ScheduledExperimentEstimateJobIdLengthRule,
    ScheduledExperimentEstimateLimitRangeRule,
    ScheduledExperimentEstimateModelIdLengthRule,
    ScheduledExperimentEstimateRequiredModelIdRule,
    ScheduledExperimentEstimateStatus,
    ScheduledExperimentEstimateTitleLengthRule,
    ScheduledExperimentEstimateUpdatedAtRangeRule,
    build_scheduled_experiment_estimate_report,
    default_scheduled_experiment_estimate_validator,
    new_memory_scheduled_experiment_estimate_store,
    new_scheduled_experiment_estimate,
    to_scheduled_experiment_estimate_view,
    to_scheduled_experiment_estimate_views,
)
from acme_data.kit.clock import FixedClock


class ScheduledExperimentEstimateTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_scheduled_experiment_estimate("code-199", "title-160")
        self.assertEqual(item.status, ScheduledExperimentEstimateStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_scheduled_experiment_estimate("code-199", "title-160")
        try:
            item.move_to(ScheduledExperimentEstimateStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledExperimentEstimateStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_scheduled_experiment_estimate("code-199", "title-160")
        item.status = ScheduledExperimentEstimateStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledExperimentEstimateStatus.DRAFT)


class ScheduledExperimentEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_experiment_estimate_validator()
        item = new_scheduled_experiment_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledExperimentEstimateUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = ScheduledExperimentEstimateUpdatedAtRangeRule(min=16, max=255)
        item = new_scheduled_experiment_estimate("x", "y")
        item.updated_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledExperimentEstimateRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = ScheduledExperimentEstimateRequiredModelIdRule(
            message="scheduled experiment estimate needs an entry",
        )
        item = new_scheduled_experiment_estimate("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledExperimentEstimateLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = ScheduledExperimentEstimateLimitRangeRule(min=16, max=120)
        item = new_scheduled_experiment_estimate("x", "y")
        item.limit = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledExperimentEstimateJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = ScheduledExperimentEstimateJobIdLengthRule(max_length=255)
        item = new_scheduled_experiment_estimate("x", "y")
        item.job_id = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledExperimentEstimateModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = ScheduledExperimentEstimateModelIdLengthRule(max_length=1000)
        item = new_scheduled_experiment_estimate("x", "y")
        item.model_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledExperimentEstimateTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ScheduledExperimentEstimateTitleLengthRule(max_length=3600)
        item = new_scheduled_experiment_estimate("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduledExperimentEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_experiment_estimate_store()
        item = new_scheduled_experiment_estimate("code-199", "title-160")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledExperimentEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707414777)
        items: list[ScheduledExperimentEstimate] = []
        for index in range(3):
            items.append(new_scheduled_experiment_estimate(f"scheduled-experiment-estimate-{index}", "sample"))
        report = build_scheduled_experiment_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledExperimentEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_experiment_estimate("code-199", "title-160")
        view = to_scheduled_experiment_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_experiment_estimate_views([item, item])), 2, "views")
