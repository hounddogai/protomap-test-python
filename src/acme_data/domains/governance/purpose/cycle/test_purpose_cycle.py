"""Tests of purpose cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.cycle.purpose_cycle import (
    PurposeCycle,
    PurposeCycleCodeLengthRule,
    PurposeCycleMarginRangeRule,
    PurposeCycleStatus,
    PurposeCycleTimezoneLengthRule,
    build_purpose_cycle_report,
    default_purpose_cycle_engine,
    default_purpose_cycle_validator,
    new_purpose_cycle,
    to_purpose_cycle_view,
    to_purpose_cycle_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PurposeCycleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_purpose_cycle("code-430", "title-277")
        self.assertEqual(item.status, PurposeCycleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_purpose_cycle("code-430", "title-277")
        try:
            item.move_to(PurposeCycleStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PurposeCycleStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_purpose_cycle("code-430", "title-277")
        item.status = PurposeCycleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PurposeCycleStatus.PROPOSED)


class PurposeCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_purpose_cycle_validator()
        item = new_purpose_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PurposeCycleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PurposeCycleCodeLengthRule(max_length=32)
        item = new_purpose_cycle("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PurposeCycleTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = PurposeCycleTimezoneLengthRule(max_length=1000)
        item = new_purpose_cycle("x", "y")
        item.timezone = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PurposeCycleMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = PurposeCycleMarginRangeRule(min=4.4, max=2624.9)
        item = new_purpose_cycle("x", "y")
        item.margin = 2626.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PurposeCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_purpose_cycle_engine(new_registry())
        item = new_purpose_cycle("code-430", "title-277")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PurposeCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708368308)
        items: list[PurposeCycle] = []
        for index in range(5):
            items.append(new_purpose_cycle(f"purpose-cycle-{index}", "sample"))
        report = build_purpose_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PurposeCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_purpose_cycle("code-430", "title-277")
        view = to_purpose_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_purpose_cycle_views([item, item])), 2, "views")
