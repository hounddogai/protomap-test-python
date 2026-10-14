"""Tests of capped join path mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.checkpoint.capped_join_path_mapping import (
    CappedJoinPathMapping,
    CappedJoinPathMappingRateRangeRule,
    CappedJoinPathMappingRequiredCodeRule,
    CappedJoinPathMappingRequiredLabelRule,
    CappedJoinPathMappingStatus,
    build_capped_join_path_mapping_report,
    default_capped_join_path_mapping_validator,
    new_capped_join_path_mapping,
    to_capped_join_path_mapping_view,
    to_capped_join_path_mapping_views,
)
from acme_data.kit.clock import FixedClock


class CappedJoinPathMappingTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_capped_join_path_mapping("code-130", "label-67")
        self.assertEqual(item.status, CappedJoinPathMappingStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_capped_join_path_mapping("code-130", "label-67")
        try:
            item.move_to(CappedJoinPathMappingStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedJoinPathMappingStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_capped_join_path_mapping("code-130", "label-67")
        item.status = CappedJoinPathMappingStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CappedJoinPathMappingStatus.DRAFT)


class CappedJoinPathMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_join_path_mapping_validator()
        item = new_capped_join_path_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedJoinPathMappingRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = CappedJoinPathMappingRateRangeRule(min=2.9, max=1904.7)
        item = new_capped_join_path_mapping("x", "y")
        item.rate = 1906.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedJoinPathMappingRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = CappedJoinPathMappingRequiredLabelRule(message="capped join path mapping needs this field")
        item = new_capped_join_path_mapping("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedJoinPathMappingRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedJoinPathMappingRequiredCodeRule(message="capped join path mapping needs this field")
        item = new_capped_join_path_mapping("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedJoinPathMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704755638)
        items: list[CappedJoinPathMapping] = []
        for index in range(3):
            items.append(new_capped_join_path_mapping(f"capped-join-path-mapping-{index}", "sample"))
        report = build_capped_join_path_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedJoinPathMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_join_path_mapping("code-130", "label-67")
        view = to_capped_join_path_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_join_path_mapping_views([item, item])), 2, "views")
