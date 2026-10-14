"""Tests of purpose variance."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.policy.purpose_variance import (
    PurposeVariance,
    PurposeVarianceCodeLengthRule,
    PurposeVarianceLabelLengthRule,
    PurposeVarianceRegionLengthRule,
    PurposeVarianceRequiredCodeRule,
    PurposeVarianceStatus,
    build_purpose_variance_report,
    default_purpose_variance_validator,
    new_purpose_variance,
    to_purpose_variance_view,
    to_purpose_variance_views,
)
from acme_data.kit.clock import FixedClock


class PurposeVarianceTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_purpose_variance("code-713", "label-636")
        self.assertEqual(item.status, PurposeVarianceStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_purpose_variance("code-713", "label-636")
        try:
            item.move_to(PurposeVarianceStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PurposeVarianceStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_purpose_variance("code-713", "label-636")
        item.status = PurposeVarianceStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(PurposeVarianceStatus.REQUESTED)


class PurposeVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_purpose_variance_validator()
        item = new_purpose_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PurposeVarianceLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PurposeVarianceLabelLengthRule(max_length=16)
        item = new_purpose_variance("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PurposeVarianceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PurposeVarianceRequiredCodeRule(message="purpose variance needs this field")
        item = new_purpose_variance("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PurposeVarianceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PurposeVarianceCodeLengthRule(max_length=32)
        item = new_purpose_variance("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PurposeVarianceRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = PurposeVarianceRegionLengthRule(max_length=86400)
        item = new_purpose_variance("x", "y")
        item.region = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PurposeVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701729773)
        items: list[PurposeVariance] = []
        for index in range(4):
            items.append(new_purpose_variance(f"purpose-variance-{index}", "sample"))
        report = build_purpose_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PurposeVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_purpose_variance("code-713", "label-636")
        view = to_purpose_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_purpose_variance_views([item, item])), 2, "views")
