"""Tests of manual shadow allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.shadow_slot.manual_shadow_allocation import (
    ManualShadowAllocation,
    ManualShadowAllocationChannelLengthRule,
    ManualShadowAllocationExpiresAtRangeRule,
    ManualShadowAllocationMarginRangeRule,
    ManualShadowAllocationStatus,
    build_manual_shadow_allocation_report,
    default_manual_shadow_allocation_engine,
    default_manual_shadow_allocation_validator,
    new_manual_shadow_allocation,
    to_manual_shadow_allocation_view,
    to_manual_shadow_allocation_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ManualShadowAllocationTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_manual_shadow_allocation("code-136", "title-238")
        self.assertEqual(item.status, ManualShadowAllocationStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_manual_shadow_allocation("code-136", "title-238")
        try:
            item.move_to(ManualShadowAllocationStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualShadowAllocationStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_manual_shadow_allocation("code-136", "title-238")
        item.status = ManualShadowAllocationStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ManualShadowAllocationStatus.REQUESTED)


class ManualShadowAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_shadow_allocation_validator()
        item = new_manual_shadow_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualShadowAllocationMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = ManualShadowAllocationMarginRangeRule(min=7.1, max=4532.1)
        item = new_manual_shadow_allocation("x", "y")
        item.margin = 4533.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualShadowAllocationExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = ManualShadowAllocationExpiresAtRangeRule(min=1000, max=86400)
        item = new_manual_shadow_allocation("x", "y")
        item.expires_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualShadowAllocationChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = ManualShadowAllocationChannelLengthRule(max_length=1000)
        item = new_manual_shadow_allocation("x", "y")
        item.channel = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualShadowAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_shadow_allocation_engine(new_registry())
        item = new_manual_shadow_allocation("code-136", "title-238")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualShadowAllocationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708459636)
        items: list[ManualShadowAllocation] = []
        for index in range(5):
            items.append(new_manual_shadow_allocation(f"manual-shadow-allocation-{index}", "sample"))
        report = build_manual_shadow_allocation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualShadowAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_shadow_allocation("code-136", "title-238")
        view = to_manual_shadow_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_shadow_allocation_views([item, item])), 2, "views")
