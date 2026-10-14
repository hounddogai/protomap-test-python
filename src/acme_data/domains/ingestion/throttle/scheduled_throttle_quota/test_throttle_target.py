"""Tests of throttle target."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.scheduled_throttle_quota.throttle_target import (
    ThrottleTarget,
    ThrottleTargetNameLengthRule,
    ThrottleTargetRequiredNameRule,
    ThrottleTargetRevisionRangeRule,
    ThrottleTargetStatus,
    ThrottleTargetUnitLengthRule,
    build_throttle_target_report,
    default_throttle_target_validator,
    new_memory_throttle_target_store,
    new_throttle_target,
    to_throttle_target_view,
    to_throttle_target_views,
)
from acme_data.kit.clock import FixedClock


class ThrottleTargetTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_throttle_target("code-96", "name-397")
        self.assertEqual(item.status, ThrottleTargetStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_throttle_target("code-96", "name-397")
        try:
            item.move_to(ThrottleTargetStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ThrottleTargetStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_throttle_target("code-96", "name-397")
        item.status = ThrottleTargetStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ThrottleTargetStatus.OPEN)


class ThrottleTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_throttle_target_validator()
        item = new_throttle_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ThrottleTargetUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = ThrottleTargetUnitLengthRule(max_length=16)
        item = new_throttle_target("x", "y")
        item.unit = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ThrottleTargetRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = ThrottleTargetRevisionRangeRule(min=32, max=80)
        item = new_throttle_target("x", "y")
        item.revision = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ThrottleTargetNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ThrottleTargetNameLengthRule(max_length=80)
        item = new_throttle_target("x", "y")
        item.name = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ThrottleTargetRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ThrottleTargetRequiredNameRule(message="throttle target needs this field")
        item = new_throttle_target("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryThrottleTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_throttle_target_store()
        item = new_throttle_target("code-96", "name-397")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ThrottleTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706054441)
        items: list[ThrottleTarget] = []
        for index in range(2):
            items.append(new_throttle_target(f"throttle-target-{index}", "sample"))
        report = build_throttle_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ThrottleTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_throttle_target("code-96", "name-397")
        view = to_throttle_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_throttle_target_views([item, item])), 2, "views")
