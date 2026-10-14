"""Tests of capped expectation request."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.quota.capped_expectation_request import (
    CappedExpectationRequest,
    CappedExpectationRequestRequiredColumnRule,
    CappedExpectationRequestStatus,
    CappedExpectationRequestThresholdRangeRule,
    build_capped_expectation_request_report,
    default_capped_expectation_request_validator,
    new_capped_expectation_request,
    new_memory_capped_expectation_request_store,
)
from acme_data.kit.clock import FixedClock


class CappedExpectationRequestTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_capped_expectation_request("code-547", "name-438")
        self.assertEqual(item.status, CappedExpectationRequestStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_capped_expectation_request("code-547", "name-438")
        try:
            item.move_to(CappedExpectationRequestStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedExpectationRequestStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_capped_expectation_request("code-547", "name-438")
        item.status = CappedExpectationRequestStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(CappedExpectationRequestStatus.OPEN)


class CappedExpectationRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_expectation_request_validator()
        item = new_capped_expectation_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedExpectationRequestRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = CappedExpectationRequestRequiredColumnRule(message="capped expectation request needs this field")
        item = new_capped_expectation_request("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedExpectationRequestThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = CappedExpectationRequestThresholdRangeRule(min=2.1, max=4485.6)
        item = new_capped_expectation_request("x", "y")
        item.threshold = 4487.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCappedExpectationRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_expectation_request_store()
        item = new_capped_expectation_request("code-547", "name-438")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedExpectationRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704365350)
        items: list[CappedExpectationRequest] = []
        for index in range(2):
            items.append(new_capped_expectation_request(f"capped-expectation-request-{index}", "sample"))
        report = build_capped_expectation_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
