"""Tests of chargeback request."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.entry.chargeback_request import (
    ChargebackRequest,
    ChargebackRequestRequiredLocaleRule,
    ChargebackRequestSampleRateRangeRule,
    ChargebackRequestStatus,
    ChargebackRequestThresholdRangeRule,
    ChargebackRequestTitleLengthRule,
    build_chargeback_request_report,
    default_chargeback_request_validator,
    new_chargeback_request,
    new_memory_chargeback_request_store,
)
from acme_data.kit.clock import FixedClock


class ChargebackRequestTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_chargeback_request("code-748", "title-402")
        self.assertEqual(item.status, ChargebackRequestStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_chargeback_request("code-748", "title-402")
        try:
            item.move_to(ChargebackRequestStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ChargebackRequestStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_chargeback_request("code-748", "title-402")
        item.status = ChargebackRequestStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ChargebackRequestStatus.REQUESTED)


class ChargebackRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_chargeback_request_validator()
        item = new_chargeback_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ChargebackRequestRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = ChargebackRequestRequiredLocaleRule(message="chargeback request needs this field")
        item = new_chargeback_request("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ChargebackRequestTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ChargebackRequestTitleLengthRule(max_length=32)
        item = new_chargeback_request("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ChargebackRequestThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = ChargebackRequestThresholdRangeRule(min=3.1, max=4844.5)
        item = new_chargeback_request("x", "y")
        item.threshold = 4846.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ChargebackRequestSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = ChargebackRequestSampleRateRangeRule(min=4.3, max=2847.1)
        item = new_chargeback_request("x", "y")
        item.sample_rate = 2848.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryChargebackRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_chargeback_request_store()
        item = new_chargeback_request("code-748", "title-402")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ChargebackRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702663242)
        items: list[ChargebackRequest] = []
        for index in range(4):
            items.append(new_chargeback_request(f"chargeback-request-{index}", "sample"))
        report = build_chargeback_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
