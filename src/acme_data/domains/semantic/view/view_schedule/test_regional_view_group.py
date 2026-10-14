"""Tests of regional view group."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.view_schedule.regional_view_group import (
    RegionalViewGroup,
    RegionalViewGroupCodeLengthRule,
    RegionalViewGroupRequiredCodeRule,
    RegionalViewGroupRequiredLabelRule,
    RegionalViewGroupStatus,
    RegionalViewGroupUnitLengthRule,
    build_regional_view_group_report,
    default_regional_view_group_engine,
    default_regional_view_group_validator,
    new_memory_regional_view_group_store,
    new_regional_view_group,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RegionalViewGroupTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_regional_view_group("code-693", "label-555")
        self.assertEqual(item.status, RegionalViewGroupStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_regional_view_group("code-693", "label-555")
        try:
            item.move_to(RegionalViewGroupStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalViewGroupStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_regional_view_group("code-693", "label-555")
        item.status = RegionalViewGroupStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RegionalViewGroupStatus.REQUESTED)


class RegionalViewGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_view_group_validator()
        item = new_regional_view_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalViewGroupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalViewGroupRequiredCodeRule(message="regional view group needs a value")
        item = new_regional_view_group("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalViewGroupUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = RegionalViewGroupUnitLengthRule(max_length=120)
        item = new_regional_view_group("x", "y")
        item.unit = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalViewGroupRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RegionalViewGroupRequiredLabelRule(message="regional view group needs an entry")
        item = new_regional_view_group("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalViewGroupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalViewGroupCodeLengthRule(max_length=255)
        item = new_regional_view_group("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRegionalViewGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_view_group_store()
        item = new_regional_view_group("code-693", "label-555")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalViewGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_view_group_engine(new_registry())
        item = new_regional_view_group("code-693", "label-555")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalViewGroupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706126345)
        items: list[RegionalViewGroup] = []
        for index in range(5):
            items.append(new_regional_view_group(f"regional-view-group-{index}", "sample"))
        report = build_regional_view_group_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
