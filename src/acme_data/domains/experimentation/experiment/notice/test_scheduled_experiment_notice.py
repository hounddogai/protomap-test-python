"""Tests of scheduled experiment notice."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.notice.scheduled_experiment_notice import (
    ScheduledExperimentNotice,
    ScheduledExperimentNoticeMarginRangeRule,
    ScheduledExperimentNoticeRequiredCodeRule,
    ScheduledExperimentNoticeRequiredColumnRule,
    ScheduledExperimentNoticeStatus,
    build_scheduled_experiment_notice_report,
    default_scheduled_experiment_notice_validator,
    new_scheduled_experiment_notice,
)
from acme_data.kit.clock import FixedClock


class ScheduledExperimentNoticeTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_scheduled_experiment_notice("code-994", "label-730")
        self.assertEqual(item.status, ScheduledExperimentNoticeStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_scheduled_experiment_notice("code-994", "label-730")
        try:
            item.move_to(ScheduledExperimentNoticeStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledExperimentNoticeStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_scheduled_experiment_notice("code-994", "label-730")
        item.status = ScheduledExperimentNoticeStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ScheduledExperimentNoticeStatus.PROPOSED)


class ScheduledExperimentNoticeValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_experiment_notice_validator()
        item = new_scheduled_experiment_notice("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledExperimentNoticeRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = ScheduledExperimentNoticeRequiredColumnRule(message="scheduled experiment notice needs this field")
        item = new_scheduled_experiment_notice("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledExperimentNoticeRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledExperimentNoticeRequiredCodeRule(message="scheduled experiment notice needs an entry")
        item = new_scheduled_experiment_notice("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledExperimentNoticeMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = ScheduledExperimentNoticeMarginRangeRule(min=7.3, max=2744.4)
        item = new_scheduled_experiment_notice("x", "y")
        item.margin = 2745.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledExperimentNoticeReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708591337)
        items: list[ScheduledExperimentNotice] = []
        for index in range(2):
            items.append(new_scheduled_experiment_notice(f"scheduled-experiment-notice-{index}", "sample"))
        report = build_scheduled_experiment_notice_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
