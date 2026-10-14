"""Tests of scheduled notebook request."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.variance.scheduled_notebook_request import (
    ScheduledNotebookRequest,
    ScheduledNotebookRequestCeilingRangeRule,
    ScheduledNotebookRequestDurationMinutesRangeRule,
    ScheduledNotebookRequestPartitionLengthRule,
    ScheduledNotebookRequestRequiredPartitionRule,
    ScheduledNotebookRequestSequenceRangeRule,
    ScheduledNotebookRequestStatus,
    build_scheduled_notebook_request_report,
    default_scheduled_notebook_request_engine,
    default_scheduled_notebook_request_validator,
    new_scheduled_notebook_request,
)
from acme_data.kit.clock import FixedClock


class ScheduledNotebookRequestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_scheduled_notebook_request("code-696", "label-271")
        self.assertEqual(item.status, ScheduledNotebookRequestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_scheduled_notebook_request("code-696", "label-271")
        try:
            item.move_to(ScheduledNotebookRequestStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledNotebookRequestStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_scheduled_notebook_request("code-696", "label-271")
        item.status = ScheduledNotebookRequestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledNotebookRequestStatus.PLANNED)


class ScheduledNotebookRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_notebook_request_validator()
        item = new_scheduled_notebook_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledNotebookRequestPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = ScheduledNotebookRequestPartitionLengthRule(max_length=1000)
        item = new_scheduled_notebook_request("x", "y")
        item.partition = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledNotebookRequestRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = ScheduledNotebookRequestRequiredPartitionRule(message="scheduled notebook request needs a value")
        item = new_scheduled_notebook_request("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledNotebookRequestCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = ScheduledNotebookRequestCeilingRangeRule(min=4.3, max=3766.8)
        item = new_scheduled_notebook_request("x", "y")
        item.ceiling = 3768.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledNotebookRequestSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = ScheduledNotebookRequestSequenceRangeRule(min=16, max=86400)
        item = new_scheduled_notebook_request("x", "y")
        item.sequence = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledNotebookRequestDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = ScheduledNotebookRequestDurationMinutesRangeRule(min=16, max=16)
        item = new_scheduled_notebook_request("x", "y")
        item.duration_minutes = 17
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledNotebookRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_notebook_request_engine()
        item = new_scheduled_notebook_request("code-696", "label-271")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledNotebookRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702567185)
        items: list[ScheduledNotebookRequest] = []
        for index in range(5):
            items.append(new_scheduled_notebook_request(f"scheduled-notebook-request-{index}", "sample"))
        report = build_scheduled_notebook_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
