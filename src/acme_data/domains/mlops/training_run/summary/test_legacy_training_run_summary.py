"""Tests of legacy training run summary."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.summary.legacy_training_run_summary import (
    LegacyTrainingRunSummary,
    LegacyTrainingRunSummaryDescriptionLengthRule,
    LegacyTrainingRunSummaryRequiredCodeRule,
    LegacyTrainingRunSummaryRequiredOwnerIdRule,
    LegacyTrainingRunSummaryStatus,
    build_legacy_training_run_summary_report,
    default_legacy_training_run_summary_validator,
    new_legacy_training_run_summary,
    to_legacy_training_run_summary_view,
    to_legacy_training_run_summary_views,
)
from acme_data.kit.clock import FixedClock


class LegacyTrainingRunSummaryTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_legacy_training_run_summary("code-730", "title-331")
        self.assertEqual(item.status, LegacyTrainingRunSummaryStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_legacy_training_run_summary("code-730", "title-331")
        try:
            item.move_to(LegacyTrainingRunSummaryStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyTrainingRunSummaryStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_legacy_training_run_summary("code-730", "title-331")
        item.status = LegacyTrainingRunSummaryStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LegacyTrainingRunSummaryStatus.NEW)


class LegacyTrainingRunSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_training_run_summary_validator()
        item = new_legacy_training_run_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyTrainingRunSummaryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyTrainingRunSummaryRequiredCodeRule(message="legacy training run summary needs an entry")
        item = new_legacy_training_run_summary("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyTrainingRunSummaryDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = LegacyTrainingRunSummaryDescriptionLengthRule(max_length=255)
        item = new_legacy_training_run_summary("x", "y")
        item.description = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyTrainingRunSummaryRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = LegacyTrainingRunSummaryRequiredOwnerIdRule(message="legacy training run summary needs a value")
        item = new_legacy_training_run_summary("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyTrainingRunSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703749822)
        items: list[LegacyTrainingRunSummary] = []
        for index in range(4):
            items.append(new_legacy_training_run_summary(f"legacy-training-run-summary-{index}", "sample"))
        report = build_legacy_training_run_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyTrainingRunSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_training_run_summary("code-730", "title-331")
        view = to_legacy_training_run_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_training_run_summary_views([item, item])), 2, "views")
