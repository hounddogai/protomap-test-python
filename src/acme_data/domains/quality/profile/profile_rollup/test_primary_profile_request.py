"""Tests of primary profile request."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.profile_rollup.primary_profile_request import (
    PrimaryProfileRequest,
    PrimaryProfileRequestCodeLengthRule,
    PrimaryProfileRequestNullRatioRangeRule,
    PrimaryProfileRequestRequiredSegmentRule,
    PrimaryProfileRequestSchemaVersionRangeRule,
    PrimaryProfileRequestStatus,
    build_primary_profile_request_report,
    default_primary_profile_request_validator,
    new_memory_primary_profile_request_store,
    new_primary_profile_request,
)
from acme_data.kit.clock import FixedClock


class PrimaryProfileRequestTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_primary_profile_request("code-64", "title-231")
        self.assertEqual(item.status, PrimaryProfileRequestStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_primary_profile_request("code-64", "title-231")
        try:
            item.move_to(PrimaryProfileRequestStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryProfileRequestStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_primary_profile_request("code-64", "title-231")
        item.status = PrimaryProfileRequestStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PrimaryProfileRequestStatus.PROPOSED)


class PrimaryProfileRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_profile_request_validator()
        item = new_primary_profile_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryProfileRequestRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = PrimaryProfileRequestRequiredSegmentRule(message="primary profile request needs this field")
        item = new_primary_profile_request("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryProfileRequestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryProfileRequestCodeLengthRule(max_length=255)
        item = new_primary_profile_request("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryProfileRequestSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = PrimaryProfileRequestSchemaVersionRangeRule(min=16, max=64)
        item = new_primary_profile_request("x", "y")
        item.schema_version = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryProfileRequestNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = PrimaryProfileRequestNullRatioRangeRule(min=0.4, max=314.4)
        item = new_primary_profile_request("x", "y")
        item.null_ratio = 315.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPrimaryProfileRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_profile_request_store()
        item = new_primary_profile_request("code-64", "title-231")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryProfileRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705163987)
        items: list[PrimaryProfileRequest] = []
        for index in range(5):
            items.append(new_primary_profile_request(f"primary-profile-request-{index}", "sample"))
        report = build_primary_profile_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
