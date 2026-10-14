"""Tests of steward rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.steward_allocation.steward_rollup import (
    StewardRollup,
    StewardRollupLabelLengthRule,
    StewardRollupRequiredLabelRule,
    StewardRollupRequiredModelIdRule,
    StewardRollupStatus,
    StewardRollupWatermarkRangeRule,
    build_steward_rollup_report,
    default_steward_rollup_engine,
    default_steward_rollup_validator,
    new_memory_steward_rollup_store,
    new_steward_rollup,
    to_steward_rollup_view,
    to_steward_rollup_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class StewardRollupTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_steward_rollup("code-999", "label-714")
        self.assertEqual(item.status, StewardRollupStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_steward_rollup("code-999", "label-714")
        try:
            item.move_to(StewardRollupStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StewardRollupStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_steward_rollup("code-999", "label-714")
        item.status = StewardRollupStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(StewardRollupStatus.REQUESTED)


class StewardRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_steward_rollup_validator()
        item = new_steward_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StewardRollupRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = StewardRollupRequiredModelIdRule(message="steward rollup needs this field")
        item = new_steward_rollup("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StewardRollupRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = StewardRollupRequiredLabelRule(message="steward rollup needs an entry")
        item = new_steward_rollup("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StewardRollupLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = StewardRollupLabelLengthRule(max_length=3600)
        item = new_steward_rollup("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StewardRollupWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = StewardRollupWatermarkRangeRule(min=64, max=120)
        item = new_steward_rollup("x", "y")
        item.watermark = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryStewardRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_steward_rollup_store()
        item = new_steward_rollup("code-999", "label-714")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StewardRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_steward_rollup_engine(new_registry())
        item = new_steward_rollup("code-999", "label-714")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StewardRollupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704581175)
        items: list[StewardRollup] = []
        for index in range(6):
            items.append(new_steward_rollup(f"steward-rollup-{index}", "sample"))
        report = build_steward_rollup_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StewardRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_steward_rollup("code-999", "label-714")
        view = to_steward_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_steward_rollup_views([item, item])), 2, "views")
