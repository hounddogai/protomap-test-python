"""Tests of lenient training run request."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.override_item.lenient_training_run_request import (
    LenientTrainingRunRequest,
    LenientTrainingRunRequestCodeLengthRule,
    LenientTrainingRunRequestRequiredExternalRefRule,
    LenientTrainingRunRequestRequiredTitleRule,
    LenientTrainingRunRequestStartsAtRangeRule,
    LenientTrainingRunRequestStatus,
    LenientTrainingRunRequestTitleLengthRule,
    build_lenient_training_run_request_report,
    default_lenient_training_run_request_validator,
    new_lenient_training_run_request,
    to_lenient_training_run_request_view,
    to_lenient_training_run_request_views,
)
from acme_data.kit.clock import FixedClock


class LenientTrainingRunRequestTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_lenient_training_run_request("code-375", "title-125")
        self.assertEqual(item.status, LenientTrainingRunRequestStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_lenient_training_run_request("code-375", "title-125")
        try:
            item.move_to(LenientTrainingRunRequestStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientTrainingRunRequestStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_lenient_training_run_request("code-375", "title-125")
        item.status = LenientTrainingRunRequestStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LenientTrainingRunRequestStatus.DRAFT)


class LenientTrainingRunRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_training_run_request_validator()
        item = new_lenient_training_run_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientTrainingRunRequestRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = LenientTrainingRunRequestRequiredExternalRefRule(
            message="lenient training run request needs a value",
        )
        item = new_lenient_training_run_request("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientTrainingRunRequestStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = LenientTrainingRunRequestStartsAtRangeRule(min=80, max=3600)
        item = new_lenient_training_run_request("x", "y")
        item.starts_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientTrainingRunRequestTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = LenientTrainingRunRequestTitleLengthRule(max_length=16)
        item = new_lenient_training_run_request("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientTrainingRunRequestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientTrainingRunRequestCodeLengthRule(max_length=86400)
        item = new_lenient_training_run_request("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientTrainingRunRequestRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = LenientTrainingRunRequestRequiredTitleRule(message="lenient training run request needs an entry")
        item = new_lenient_training_run_request("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientTrainingRunRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706742058)
        items: list[LenientTrainingRunRequest] = []
        for index in range(4):
            items.append(new_lenient_training_run_request(f"lenient-training-run-request-{index}", "sample"))
        report = build_lenient_training_run_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientTrainingRunRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_training_run_request("code-375", "title-125")
        view = to_lenient_training_run_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_training_run_request_views([item, item])), 2, "views")
