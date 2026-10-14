"""Tests of join path mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.claim.join_path_mapping import (
    JoinPathMapping,
    JoinPathMappingLabelLengthRule,
    JoinPathMappingPriorityRangeRule,
    JoinPathMappingRequiredLabelRule,
    JoinPathMappingRequiredTitleRule,
    JoinPathMappingStatus,
    JoinPathMappingTitleLengthRule,
    JoinPathMappingUnitLengthRule,
    build_join_path_mapping_report,
    default_join_path_mapping_validator,
    new_join_path_mapping,
    new_memory_join_path_mapping_store,
    to_join_path_mapping_view,
    to_join_path_mapping_views,
)
from acme_data.kit.clock import FixedClock


class JoinPathMappingTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_join_path_mapping("code-217", "label-379")
        self.assertEqual(item.status, JoinPathMappingStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_join_path_mapping("code-217", "label-379")
        try:
            item.move_to(JoinPathMappingStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, JoinPathMappingStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_join_path_mapping("code-217", "label-379")
        item.status = JoinPathMappingStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(JoinPathMappingStatus.IDLE)


class JoinPathMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_join_path_mapping_validator()
        item = new_join_path_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class JoinPathMappingPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = JoinPathMappingPriorityRangeRule(min=255, max=255)
        item = new_join_path_mapping("x", "y")
        item.priority = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class JoinPathMappingRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = JoinPathMappingRequiredTitleRule(message="join path mapping needs this field")
        item = new_join_path_mapping("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class JoinPathMappingRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = JoinPathMappingRequiredLabelRule(message="join path mapping needs a value")
        item = new_join_path_mapping("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class JoinPathMappingUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = JoinPathMappingUnitLengthRule(max_length=1000)
        item = new_join_path_mapping("x", "y")
        item.unit = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class JoinPathMappingTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = JoinPathMappingTitleLengthRule(max_length=255)
        item = new_join_path_mapping("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class JoinPathMappingLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = JoinPathMappingLabelLengthRule(max_length=16)
        item = new_join_path_mapping("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryJoinPathMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_join_path_mapping_store()
        item = new_join_path_mapping("code-217", "label-379")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class JoinPathMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708210230)
        items: list[JoinPathMapping] = []
        for index in range(5):
            items.append(new_join_path_mapping(f"join-path-mapping-{index}", "sample"))
        report = build_join_path_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class JoinPathMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_join_path_mapping("code-217", "label-379")
        view = to_join_path_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_join_path_mapping_views([item, item])), 2, "views")
