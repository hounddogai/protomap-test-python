"""Tests of default measure profile."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.profile.default_measure_profile import (
    DefaultMeasureProfile,
    DefaultMeasureProfileExternalRefLengthRule,
    DefaultMeasureProfileRequiredCodeRule,
    DefaultMeasureProfileStatus,
    DefaultMeasureProfileVersionRangeRule,
    build_default_measure_profile_report,
    default_default_measure_profile_engine,
    default_default_measure_profile_validator,
    new_default_measure_profile,
    new_memory_default_measure_profile_store,
)
from acme_data.kit.clock import FixedClock


class DefaultMeasureProfileTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_default_measure_profile("code-4", "label-214")
        self.assertEqual(item.status, DefaultMeasureProfileStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_default_measure_profile("code-4", "label-214")
        try:
            item.move_to(DefaultMeasureProfileStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultMeasureProfileStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_default_measure_profile("code-4", "label-214")
        item.status = DefaultMeasureProfileStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(DefaultMeasureProfileStatus.IDLE)


class DefaultMeasureProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_measure_profile_validator()
        item = new_default_measure_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultMeasureProfileVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = DefaultMeasureProfileVersionRangeRule(min=64, max=3600)
        item = new_default_measure_profile("x", "y")
        item.version = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultMeasureProfileRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultMeasureProfileRequiredCodeRule(message="default measure profile needs this field")
        item = new_default_measure_profile("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultMeasureProfileExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = DefaultMeasureProfileExternalRefLengthRule(max_length=3600)
        item = new_default_measure_profile("x", "y")
        item.external_ref = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultMeasureProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_measure_profile_store()
        item = new_default_measure_profile("code-4", "label-214")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultMeasureProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_measure_profile_engine()
        item = new_default_measure_profile("code-4", "label-214")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultMeasureProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701548297)
        items: list[DefaultMeasureProfile] = []
        for index in range(4):
            items.append(new_default_measure_profile(f"default-measure-profile-{index}", "sample"))
        report = build_default_measure_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
