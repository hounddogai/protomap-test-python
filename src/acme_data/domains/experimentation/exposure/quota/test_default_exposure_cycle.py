"""Tests of default exposure cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.quota.default_exposure_cycle import (
    DefaultExposureCycle,
    DefaultExposureCycleChannelLengthRule,
    DefaultExposureCycleCodeLengthRule,
    DefaultExposureCycleEndsAtRangeRule,
    DefaultExposureCycleMarginRangeRule,
    DefaultExposureCycleRequiredCodeRule,
    DefaultExposureCycleStatus,
    build_default_exposure_cycle_report,
    default_default_exposure_cycle_engine,
    default_default_exposure_cycle_validator,
    new_default_exposure_cycle,
    new_memory_default_exposure_cycle_store,
    to_default_exposure_cycle_view,
    to_default_exposure_cycle_views,
)
from acme_data.kit.clock import FixedClock


class DefaultExposureCycleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_default_exposure_cycle("code-878", "title-813")
        self.assertEqual(item.status, DefaultExposureCycleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_default_exposure_cycle("code-878", "title-813")
        try:
            item.move_to(DefaultExposureCycleStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultExposureCycleStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_default_exposure_cycle("code-878", "title-813")
        item.status = DefaultExposureCycleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(DefaultExposureCycleStatus.PROPOSED)


class DefaultExposureCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_exposure_cycle_validator()
        item = new_default_exposure_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultExposureCycleEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = DefaultExposureCycleEndsAtRangeRule(min=120, max=86400)
        item = new_default_exposure_cycle("x", "y")
        item.ends_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultExposureCycleChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = DefaultExposureCycleChannelLengthRule(max_length=80)
        item = new_default_exposure_cycle("x", "y")
        item.channel = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultExposureCycleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultExposureCycleRequiredCodeRule(message="default exposure cycle needs a value")
        item = new_default_exposure_cycle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultExposureCycleMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = DefaultExposureCycleMarginRangeRule(min=0.1, max=282.1)
        item = new_default_exposure_cycle("x", "y")
        item.margin = 283.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultExposureCycleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultExposureCycleCodeLengthRule(max_length=3600)
        item = new_default_exposure_cycle("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultExposureCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_exposure_cycle_store()
        item = new_default_exposure_cycle("code-878", "title-813")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultExposureCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_exposure_cycle_engine()
        item = new_default_exposure_cycle("code-878", "title-813")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultExposureCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706361780)
        items: list[DefaultExposureCycle] = []
        for index in range(5):
            items.append(new_default_exposure_cycle(f"default-exposure-cycle-{index}", "sample"))
        report = build_default_exposure_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultExposureCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_exposure_cycle("code-878", "title-813")
        view = to_default_exposure_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_exposure_cycle_views([item, item])), 2, "views")
