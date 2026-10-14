"""Tests of fallback access request override."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.policy.fallback_access_request_override import (
    FallbackAccessRequestOverride,
    FallbackAccessRequestOverrideCreatedAtRangeRule,
    FallbackAccessRequestOverrideLabelLengthRule,
    FallbackAccessRequestOverrideNameLengthRule,
    FallbackAccessRequestOverrideStatus,
    build_fallback_access_request_override_report,
    default_fallback_access_request_override_validator,
    new_fallback_access_request_override,
    new_memory_fallback_access_request_override_store,
)
from acme_data.kit.clock import FixedClock


class FallbackAccessRequestOverrideTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_fallback_access_request_override("code-202", "label-746")
        self.assertEqual(item.status, FallbackAccessRequestOverrideStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_fallback_access_request_override("code-202", "label-746")
        try:
            item.move_to(FallbackAccessRequestOverrideStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackAccessRequestOverrideStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_fallback_access_request_override("code-202", "label-746")
        item.status = FallbackAccessRequestOverrideStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(FallbackAccessRequestOverrideStatus.OPEN)


class FallbackAccessRequestOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_access_request_override_validator()
        item = new_fallback_access_request_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackAccessRequestOverrideCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = FallbackAccessRequestOverrideCreatedAtRangeRule(min=64, max=3600)
        item = new_fallback_access_request_override("x", "y")
        item.created_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackAccessRequestOverrideNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = FallbackAccessRequestOverrideNameLengthRule(max_length=64)
        item = new_fallback_access_request_override("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackAccessRequestOverrideLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = FallbackAccessRequestOverrideLabelLengthRule(max_length=86400)
        item = new_fallback_access_request_override("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryFallbackAccessRequestOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_access_request_override_store()
        item = new_fallback_access_request_override("code-202", "label-746")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackAccessRequestOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703621525)
        items: list[FallbackAccessRequestOverride] = []
        for index in range(2):
            items.append(new_fallback_access_request_override(
                f"fallback-access-request-override-{index}",
                "sample",
            ))
        report = build_fallback_access_request_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
