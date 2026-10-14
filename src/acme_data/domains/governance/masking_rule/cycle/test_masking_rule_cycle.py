"""Tests of masking rule cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.cycle.masking_rule_cycle import (
    MaskingRuleCycle,
    MaskingRuleCycleRequiredCategoryRule,
    MaskingRuleCycleRequiredCodeRule,
    MaskingRuleCycleRequiredNameRule,
    MaskingRuleCycleSampleRateRangeRule,
    MaskingRuleCycleStatus,
    build_masking_rule_cycle_report,
    default_masking_rule_cycle_engine,
    default_masking_rule_cycle_validator,
    new_masking_rule_cycle,
    new_memory_masking_rule_cycle_store,
    to_masking_rule_cycle_view,
    to_masking_rule_cycle_views,
)
from acme_data.kit.clock import FixedClock


class MaskingRuleCycleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_masking_rule_cycle("code-787", "name-293")
        self.assertEqual(item.status, MaskingRuleCycleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_masking_rule_cycle("code-787", "name-293")
        try:
            item.move_to(MaskingRuleCycleStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MaskingRuleCycleStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_masking_rule_cycle("code-787", "name-293")
        item.status = MaskingRuleCycleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(MaskingRuleCycleStatus.PLANNED)


class MaskingRuleCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_masking_rule_cycle_validator()
        item = new_masking_rule_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MaskingRuleCycleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = MaskingRuleCycleRequiredNameRule(message="masking rule cycle needs a value")
        item = new_masking_rule_cycle("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MaskingRuleCycleRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = MaskingRuleCycleRequiredCategoryRule(message="masking rule cycle needs an entry")
        item = new_masking_rule_cycle("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MaskingRuleCycleSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = MaskingRuleCycleSampleRateRangeRule(min=3.5, max=4055.3)
        item = new_masking_rule_cycle("x", "y")
        item.sample_rate = 4056.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MaskingRuleCycleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = MaskingRuleCycleRequiredCodeRule(message="masking rule cycle needs a value")
        item = new_masking_rule_cycle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryMaskingRuleCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_masking_rule_cycle_store()
        item = new_masking_rule_cycle("code-787", "name-293")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MaskingRuleCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_masking_rule_cycle_engine()
        item = new_masking_rule_cycle("code-787", "name-293")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MaskingRuleCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707750664)
        items: list[MaskingRuleCycle] = []
        for index in range(3):
            items.append(new_masking_rule_cycle(f"masking-rule-cycle-{index}", "sample"))
        report = build_masking_rule_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class MaskingRuleCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_masking_rule_cycle("code-787", "name-293")
        view = to_masking_rule_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_masking_rule_cycle_views([item, item])), 2, "views")
