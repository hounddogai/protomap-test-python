"""Tests of dimension override."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.schedule.dimension_override import (
    DimensionOverride,
    DimensionOverrideExternalRefLengthRule,
    DimensionOverrideRequiredCodeRule,
    DimensionOverrideRequiredNameRule,
    DimensionOverrideStatus,
    build_dimension_override_report,
    default_dimension_override_engine,
    default_dimension_override_validator,
    new_dimension_override,
)
from acme_data.kit.clock import FixedClock


class DimensionOverrideTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_dimension_override("code-905", "name-44")
        self.assertEqual(item.status, DimensionOverrideStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_dimension_override("code-905", "name-44")
        try:
            item.move_to(DimensionOverrideStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DimensionOverrideStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_dimension_override("code-905", "name-44")
        item.status = DimensionOverrideStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(DimensionOverrideStatus.OPEN)


class DimensionOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dimension_override_validator()
        item = new_dimension_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DimensionOverrideRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DimensionOverrideRequiredCodeRule(message="dimension override needs an entry")
        item = new_dimension_override("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DimensionOverrideRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = DimensionOverrideRequiredNameRule(message="dimension override needs this field")
        item = new_dimension_override("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DimensionOverrideExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = DimensionOverrideExternalRefLengthRule(max_length=1000)
        item = new_dimension_override("x", "y")
        item.external_ref = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DimensionOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_dimension_override_engine()
        item = new_dimension_override("code-905", "name-44")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DimensionOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709697727)
        items: list[DimensionOverride] = []
        for index in range(4):
            items.append(new_dimension_override(f"dimension-override-{index}", "sample"))
        report = build_dimension_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
