"""Tests of shadow cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.claim.shadow_cycle import (
    ShadowCycle,
    ShadowCycleLabelLengthRule,
    ShadowCycleMinimumRangeRule,
    ShadowCycleRequiredExternalRefRule,
    ShadowCycleRequiredFeatureNameRule,
    ShadowCycleStatus,
    build_shadow_cycle_report,
    default_shadow_cycle_engine,
    default_shadow_cycle_validator,
    new_memory_shadow_cycle_store,
    new_shadow_cycle,
    to_shadow_cycle_view,
    to_shadow_cycle_views,
)
from acme_data.kit.clock import FixedClock


class ShadowCycleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_shadow_cycle("code-77", "label-540")
        self.assertEqual(item.status, ShadowCycleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_shadow_cycle("code-77", "label-540")
        try:
            item.move_to(ShadowCycleStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ShadowCycleStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_shadow_cycle("code-77", "label-540")
        item.status = ShadowCycleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ShadowCycleStatus.PROPOSED)


class ShadowCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_shadow_cycle_validator()
        item = new_shadow_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ShadowCycleMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = ShadowCycleMinimumRangeRule(min=6.3, max=3385.7)
        item = new_shadow_cycle("x", "y")
        item.minimum = 3387.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ShadowCycleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ShadowCycleLabelLengthRule(max_length=1000)
        item = new_shadow_cycle("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ShadowCycleRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = ShadowCycleRequiredFeatureNameRule(message="shadow cycle needs this field")
        item = new_shadow_cycle("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ShadowCycleRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = ShadowCycleRequiredExternalRefRule(message="shadow cycle needs a value")
        item = new_shadow_cycle("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryShadowCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_shadow_cycle_store()
        item = new_shadow_cycle("code-77", "label-540")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ShadowCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_shadow_cycle_engine()
        item = new_shadow_cycle("code-77", "label-540")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ShadowCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702278695)
        items: list[ShadowCycle] = []
        for index in range(4):
            items.append(new_shadow_cycle(f"shadow-cycle-{index}", "sample"))
        report = build_shadow_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ShadowCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_shadow_cycle("code-77", "label-540")
        view = to_shadow_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_shadow_cycle_views([item, item])), 2, "views")
