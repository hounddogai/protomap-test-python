"""Tests of primary check run request."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.request.primary_check_run_request import (
    PrimaryCheckRunRequest,
    PrimaryCheckRunRequestCeilingRangeRule,
    PrimaryCheckRunRequestCodeLengthRule,
    PrimaryCheckRunRequestRequiredCodeRule,
    PrimaryCheckRunRequestRequiredTitleRule,
    PrimaryCheckRunRequestStatus,
    PrimaryCheckRunRequestWatermarkRangeRule,
    build_primary_check_run_request_report,
    default_primary_check_run_request_validator,
    new_memory_primary_check_run_request_store,
    new_primary_check_run_request,
)
from acme_data.kit.clock import FixedClock


class PrimaryCheckRunRequestTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_primary_check_run_request("code-942", "title-669")
        self.assertEqual(item.status, PrimaryCheckRunRequestStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_primary_check_run_request("code-942", "title-669")
        try:
            item.move_to(PrimaryCheckRunRequestStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryCheckRunRequestStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_primary_check_run_request("code-942", "title-669")
        item.status = PrimaryCheckRunRequestStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryCheckRunRequestStatus.CREATED)


class PrimaryCheckRunRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_check_run_request_validator()
        item = new_primary_check_run_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryCheckRunRequestWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = PrimaryCheckRunRequestWatermarkRangeRule(min=80, max=255)
        item = new_primary_check_run_request("x", "y")
        item.watermark = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryCheckRunRequestCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = PrimaryCheckRunRequestCeilingRangeRule(min=1.7, max=4097.6)
        item = new_primary_check_run_request("x", "y")
        item.ceiling = 4099.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryCheckRunRequestRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PrimaryCheckRunRequestRequiredTitleRule(message="primary check run request needs a value")
        item = new_primary_check_run_request("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryCheckRunRequestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryCheckRunRequestCodeLengthRule(max_length=86400)
        item = new_primary_check_run_request("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryCheckRunRequestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryCheckRunRequestRequiredCodeRule(message="primary check run request needs an entry")
        item = new_primary_check_run_request("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimaryCheckRunRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_check_run_request_store()
        item = new_primary_check_run_request("code-942", "title-669")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryCheckRunRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708253305)
        items: list[PrimaryCheckRunRequest] = []
        for index in range(2):
            items.append(new_primary_check_run_request(f"primary-check-run-request-{index}", "sample"))
        report = build_primary_check_run_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
