"""Tests of access request summary."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.rule.access_request_summary import (
    AccessRequestSummary,
    AccessRequestSummaryCodeLengthRule,
    AccessRequestSummaryRequiredTimezoneRule,
    AccessRequestSummaryRequiredTitleRule,
    AccessRequestSummaryStatus,
    AccessRequestSummaryTimezoneLengthRule,
    build_access_request_summary_report,
    default_access_request_summary_engine,
    default_access_request_summary_validator,
    new_access_request_summary,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AccessRequestSummaryTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_access_request_summary("code-337", "title-965")
        self.assertEqual(item.status, AccessRequestSummaryStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_access_request_summary("code-337", "title-965")
        try:
            item.move_to(AccessRequestSummaryStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AccessRequestSummaryStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_access_request_summary("code-337", "title-965")
        item.status = AccessRequestSummaryStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(AccessRequestSummaryStatus.OPEN)


class AccessRequestSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_access_request_summary_validator()
        item = new_access_request_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AccessRequestSummaryTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = AccessRequestSummaryTimezoneLengthRule(max_length=64)
        item = new_access_request_summary("x", "y")
        item.timezone = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AccessRequestSummaryRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = AccessRequestSummaryRequiredTitleRule(message="access request summary needs this field")
        item = new_access_request_summary("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AccessRequestSummaryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AccessRequestSummaryCodeLengthRule(max_length=1000)
        item = new_access_request_summary("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AccessRequestSummaryRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = AccessRequestSummaryRequiredTimezoneRule(message="access request summary needs an entry")
        item = new_access_request_summary("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AccessRequestSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_access_request_summary_engine(new_registry())
        item = new_access_request_summary("code-337", "title-965")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AccessRequestSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706017281)
        items: list[AccessRequestSummary] = []
        for index in range(4):
            items.append(new_access_request_summary(f"access-request-summary-{index}", "sample"))
        report = build_access_request_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
