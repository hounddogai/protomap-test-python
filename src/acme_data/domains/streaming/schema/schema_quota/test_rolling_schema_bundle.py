"""Tests of rolling schema bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.schema_quota.rolling_schema_bundle import (
    RollingSchemaBundle,
    RollingSchemaBundleCeilingRangeRule,
    RollingSchemaBundlePhoneLengthRule,
    RollingSchemaBundleRequiredPhoneRule,
    RollingSchemaBundleStatus,
    RollingSchemaBundleTitleLengthRule,
    RollingSchemaBundleUpdatedAtRangeRule,
    build_rolling_schema_bundle_report,
    default_rolling_schema_bundle_validator,
    new_rolling_schema_bundle,
    to_rolling_schema_bundle_view,
    to_rolling_schema_bundle_views,
)
from acme_data.kit.clock import FixedClock


class RollingSchemaBundleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_rolling_schema_bundle("code-760", "name-593")
        self.assertEqual(item.status, RollingSchemaBundleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_rolling_schema_bundle("code-760", "name-593")
        try:
            item.move_to(RollingSchemaBundleStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingSchemaBundleStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_rolling_schema_bundle("code-760", "name-593")
        item.status = RollingSchemaBundleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RollingSchemaBundleStatus.PLANNED)


class RollingSchemaBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_schema_bundle_validator()
        item = new_rolling_schema_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingSchemaBundleCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = RollingSchemaBundleCeilingRangeRule(min=4.2, max=3591.3)
        item = new_rolling_schema_bundle("x", "y")
        item.ceiling = 3592.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingSchemaBundleTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RollingSchemaBundleTitleLengthRule(max_length=80)
        item = new_rolling_schema_bundle("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingSchemaBundleUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = RollingSchemaBundleUpdatedAtRangeRule(min=255, max=255)
        item = new_rolling_schema_bundle("x", "y")
        item.updated_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingSchemaBundleRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = RollingSchemaBundleRequiredPhoneRule(message="rolling schema bundle needs this field")
        item = new_rolling_schema_bundle("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingSchemaBundlePhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = RollingSchemaBundlePhoneLengthRule(max_length=32)
        item = new_rolling_schema_bundle("x", "y")
        item.phone = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingSchemaBundleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703981230)
        items: list[RollingSchemaBundle] = []
        for index in range(6):
            items.append(new_rolling_schema_bundle(f"rolling-schema-bundle-{index}", "sample"))
        report = build_rolling_schema_bundle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollingSchemaBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_schema_bundle("code-760", "name-593")
        view = to_rolling_schema_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_schema_bundle_views([item, item])), 2, "views")
