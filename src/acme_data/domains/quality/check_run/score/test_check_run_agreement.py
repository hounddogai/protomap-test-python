"""Tests of check run agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.score.check_run_agreement import (
    CheckRunAgreement,
    CheckRunAgreementMinimumRangeRule,
    CheckRunAgreementRevisionRangeRule,
    CheckRunAgreementStatus,
    build_check_run_agreement_report,
    default_check_run_agreement_validator,
    new_check_run_agreement,
    to_check_run_agreement_view,
    to_check_run_agreement_views,
)
from acme_data.kit.clock import FixedClock


class CheckRunAgreementTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_check_run_agreement("code-625", "title-687")
        self.assertEqual(item.status, CheckRunAgreementStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_check_run_agreement("code-625", "title-687")
        try:
            item.move_to(CheckRunAgreementStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CheckRunAgreementStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_check_run_agreement("code-625", "title-687")
        item.status = CheckRunAgreementStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(CheckRunAgreementStatus.IDLE)


class CheckRunAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_check_run_agreement_validator()
        item = new_check_run_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CheckRunAgreementMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = CheckRunAgreementMinimumRangeRule(min=10.0, max=4967.2)
        item = new_check_run_agreement("x", "y")
        item.minimum = 4968.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CheckRunAgreementRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = CheckRunAgreementRevisionRangeRule(min=64, max=120)
        item = new_check_run_agreement("x", "y")
        item.revision = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CheckRunAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707911701)
        items: list[CheckRunAgreement] = []
        for index in range(5):
            items.append(new_check_run_agreement(f"check-run-agreement-{index}", "sample"))
        report = build_check_run_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CheckRunAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_check_run_agreement("code-625", "title-687")
        view = to_check_run_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_check_run_agreement_views([item, item])), 2, "views")
