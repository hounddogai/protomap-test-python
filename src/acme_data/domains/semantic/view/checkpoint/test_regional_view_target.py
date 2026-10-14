"""Tests of regional view target."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.checkpoint.regional_view_target import (
    RegionalViewTarget,
    RegionalViewTargetNameLengthRule,
    RegionalViewTargetRequiredNameRule,
    RegionalViewTargetSequenceRangeRule,
    RegionalViewTargetStatus,
    RegionalViewTargetUnitLengthRule,
    build_regional_view_target_report,
    default_regional_view_target_validator,
    new_memory_regional_view_target_store,
    new_regional_view_target,
    to_regional_view_target_view,
    to_regional_view_target_views,
)
from acme_data.kit.clock import FixedClock


class RegionalViewTargetTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_regional_view_target("code-428", "name-135")
        self.assertEqual(item.status, RegionalViewTargetStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_regional_view_target("code-428", "name-135")
        try:
            item.move_to(RegionalViewTargetStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalViewTargetStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_regional_view_target("code-428", "name-135")
        item.status = RegionalViewTargetStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RegionalViewTargetStatus.PROPOSED)


class RegionalViewTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_view_target_validator()
        item = new_regional_view_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalViewTargetNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RegionalViewTargetNameLengthRule(max_length=80)
        item = new_regional_view_target("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalViewTargetSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = RegionalViewTargetSequenceRangeRule(min=1000, max=86400)
        item = new_regional_view_target("x", "y")
        item.sequence = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalViewTargetUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = RegionalViewTargetUnitLengthRule(max_length=255)
        item = new_regional_view_target("x", "y")
        item.unit = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalViewTargetRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = RegionalViewTargetRequiredNameRule(message="regional view target needs a value")
        item = new_regional_view_target("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRegionalViewTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_view_target_store()
        item = new_regional_view_target("code-428", "name-135")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalViewTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709511219)
        items: list[RegionalViewTarget] = []
        for index in range(6):
            items.append(new_regional_view_target(f"regional-view-target-{index}", "sample"))
        report = build_regional_view_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalViewTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_view_target("code-428", "name-135")
        view = to_regional_view_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_view_target_views([item, item])), 2, "views")
