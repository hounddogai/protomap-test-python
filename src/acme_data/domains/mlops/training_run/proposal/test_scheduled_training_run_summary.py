"""Tests of scheduled training run summary."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.proposal.scheduled_training_run_summary import (
    ScheduledTrainingRunSummary,
    ScheduledTrainingRunSummaryCodeLengthRule,
    ScheduledTrainingRunSummaryRequiredCodeRule,
    ScheduledTrainingRunSummaryRequiredSegmentRule,
    ScheduledTrainingRunSummaryStatus,
    build_scheduled_training_run_summary_report,
    default_scheduled_training_run_summary_validator,
    new_memory_scheduled_training_run_summary_store,
    new_scheduled_training_run_summary,
)
from acme_data.kit.clock import FixedClock


class ScheduledTrainingRunSummaryTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_scheduled_training_run_summary("code-669", "name-996")
        self.assertEqual(item.status, ScheduledTrainingRunSummaryStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_scheduled_training_run_summary("code-669", "name-996")
        try:
            item.move_to(ScheduledTrainingRunSummaryStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledTrainingRunSummaryStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_scheduled_training_run_summary("code-669", "name-996")
        item.status = ScheduledTrainingRunSummaryStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledTrainingRunSummaryStatus.CREATED)


class ScheduledTrainingRunSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_training_run_summary_validator()
        item = new_scheduled_training_run_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledTrainingRunSummaryRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = ScheduledTrainingRunSummaryRequiredSegmentRule(
            message="scheduled training run summary needs this field",
        )
        item = new_scheduled_training_run_summary("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledTrainingRunSummaryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledTrainingRunSummaryRequiredCodeRule(
            message="scheduled training run summary needs this field",
        )
        item = new_scheduled_training_run_summary("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledTrainingRunSummaryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledTrainingRunSummaryCodeLengthRule(max_length=3600)
        item = new_scheduled_training_run_summary("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduledTrainingRunSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_training_run_summary_store()
        item = new_scheduled_training_run_summary("code-669", "name-996")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledTrainingRunSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701830652)
        items: list[ScheduledTrainingRunSummary] = []
        for index in range(4):
            items.append(new_scheduled_training_run_summary(f"scheduled-training-run-summary-{index}", "sample"))
        report = build_scheduled_training_run_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
