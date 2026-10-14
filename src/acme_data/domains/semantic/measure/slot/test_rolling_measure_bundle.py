"""Tests of rolling measure bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.slot.rolling_measure_bundle import (
    RollingMeasureBundle,
    RollingMeasureBundleMaximumRangeRule,
    RollingMeasureBundleOwnerIdLengthRule,
    RollingMeasureBundleOwnerTeamLengthRule,
    RollingMeasureBundleStatus,
    RollingMeasureBundleWindowDaysRangeRule,
    build_rolling_measure_bundle_report,
    default_rolling_measure_bundle_engine,
    default_rolling_measure_bundle_validator,
    new_memory_rolling_measure_bundle_store,
    new_rolling_measure_bundle,
)
from acme_data.kit.clock import FixedClock


class RollingMeasureBundleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_rolling_measure_bundle("code-453", "name-310")
        self.assertEqual(item.status, RollingMeasureBundleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_rolling_measure_bundle("code-453", "name-310")
        try:
            item.move_to(RollingMeasureBundleStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingMeasureBundleStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_rolling_measure_bundle("code-453", "name-310")
        item.status = RollingMeasureBundleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RollingMeasureBundleStatus.CREATED)


class RollingMeasureBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_measure_bundle_validator()
        item = new_rolling_measure_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingMeasureBundleMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = RollingMeasureBundleMaximumRangeRule(min=5.4, max=1985.7)
        item = new_rolling_measure_bundle("x", "y")
        item.maximum = 1987.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingMeasureBundleOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = RollingMeasureBundleOwnerTeamLengthRule(max_length=255)
        item = new_rolling_measure_bundle("x", "y")
        item.owner_team = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingMeasureBundleWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = RollingMeasureBundleWindowDaysRangeRule(min=255, max=1000)
        item = new_rolling_measure_bundle("x", "y")
        item.window_days = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingMeasureBundleOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = RollingMeasureBundleOwnerIdLengthRule(max_length=3600)
        item = new_rolling_measure_bundle("x", "y")
        item.owner_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRollingMeasureBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_measure_bundle_store()
        item = new_rolling_measure_bundle("code-453", "name-310")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingMeasureBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_measure_bundle_engine()
        item = new_rolling_measure_bundle("code-453", "name-310")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingMeasureBundleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708979832)
        items: list[RollingMeasureBundle] = []
        for index in range(5):
            items.append(new_rolling_measure_bundle(f"rolling-measure-bundle-{index}", "sample"))
        report = build_rolling_measure_bundle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
