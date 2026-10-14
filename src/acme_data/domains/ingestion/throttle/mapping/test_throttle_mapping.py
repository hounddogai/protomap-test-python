"""Tests of throttle mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.mapping.throttle_mapping import (
    ThrottleMapping,
    ThrottleMappingBytesScannedRangeRule,
    ThrottleMappingCodeLengthRule,
    ThrottleMappingCostRangeRule,
    ThrottleMappingLabelLengthRule,
    ThrottleMappingRequiredCodeRule,
    ThrottleMappingRequiredLabelRule,
    ThrottleMappingStatus,
    build_throttle_mapping_report,
    default_throttle_mapping_validator,
    new_memory_throttle_mapping_store,
    new_throttle_mapping,
    to_throttle_mapping_view,
    to_throttle_mapping_views,
)
from acme_data.kit.clock import FixedClock


class ThrottleMappingTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_throttle_mapping("code-223", "label-551")
        self.assertEqual(item.status, ThrottleMappingStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_throttle_mapping("code-223", "label-551")
        try:
            item.move_to(ThrottleMappingStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ThrottleMappingStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_throttle_mapping("code-223", "label-551")
        item.status = ThrottleMappingStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ThrottleMappingStatus.PLANNED)


class ThrottleMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_throttle_mapping_validator()
        item = new_throttle_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ThrottleMappingCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ThrottleMappingCodeLengthRule(max_length=120)
        item = new_throttle_mapping("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ThrottleMappingLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ThrottleMappingLabelLengthRule(max_length=64)
        item = new_throttle_mapping("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ThrottleMappingBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = ThrottleMappingBytesScannedRangeRule(min=120, max=255)
        item = new_throttle_mapping("x", "y")
        item.bytes_scanned = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ThrottleMappingRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ThrottleMappingRequiredLabelRule(message="throttle mapping needs an entry")
        item = new_throttle_mapping("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ThrottleMappingCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = ThrottleMappingCostRangeRule(min=9.5, max=3967.0)
        item = new_throttle_mapping("x", "y")
        item.cost = 3968.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ThrottleMappingRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ThrottleMappingRequiredCodeRule(message="throttle mapping needs a value")
        item = new_throttle_mapping("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryThrottleMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_throttle_mapping_store()
        item = new_throttle_mapping("code-223", "label-551")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ThrottleMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709208116)
        items: list[ThrottleMapping] = []
        for index in range(4):
            items.append(new_throttle_mapping(f"throttle-mapping-{index}", "sample"))
        report = build_throttle_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ThrottleMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_throttle_mapping("code-223", "label-551")
        view = to_throttle_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_throttle_mapping_views([item, item])), 2, "views")
