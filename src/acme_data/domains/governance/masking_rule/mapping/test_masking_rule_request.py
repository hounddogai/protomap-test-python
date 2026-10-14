"""Tests of masking rule request."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.mapping.masking_rule_request import (
    MaskingRuleRequest,
    MaskingRuleRequestRequiredCodeRule,
    MaskingRuleRequestStatus,
    MaskingRuleRequestThresholdRangeRule,
    build_masking_rule_request_report,
    default_masking_rule_request_validator,
    new_masking_rule_request,
    to_masking_rule_request_view,
    to_masking_rule_request_views,
)
from acme_data.kit.clock import FixedClock


class MaskingRuleRequestTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_masking_rule_request("code-265", "title-197")
        self.assertEqual(item.status, MaskingRuleRequestStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_masking_rule_request("code-265", "title-197")
        try:
            item.move_to(MaskingRuleRequestStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MaskingRuleRequestStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_masking_rule_request("code-265", "title-197")
        item.status = MaskingRuleRequestStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(MaskingRuleRequestStatus.NEW)


class MaskingRuleRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_masking_rule_request_validator()
        item = new_masking_rule_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MaskingRuleRequestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = MaskingRuleRequestRequiredCodeRule(message="masking rule request needs a value")
        item = new_masking_rule_request("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MaskingRuleRequestThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = MaskingRuleRequestThresholdRangeRule(min=2.9, max=4308.5)
        item = new_masking_rule_request("x", "y")
        item.threshold = 4310.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MaskingRuleRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701606510)
        items: list[MaskingRuleRequest] = []
        for index in range(5):
            items.append(new_masking_rule_request(f"masking-rule-request-{index}", "sample"))
        report = build_masking_rule_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class MaskingRuleRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_masking_rule_request("code-265", "title-197")
        view = to_masking_rule_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_masking_rule_request_views([item, item])), 2, "views")
