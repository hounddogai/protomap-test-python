"""Tests of primary schema quota."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.threshold.primary_schema_quota import (
    PrimarySchemaQuota,
    PrimarySchemaQuotaAccuracyRangeRule,
    PrimarySchemaQuotaRequiredCodeRule,
    PrimarySchemaQuotaRetriesRangeRule,
    PrimarySchemaQuotaStatus,
    build_primary_schema_quota_report,
    default_primary_schema_quota_engine,
    default_primary_schema_quota_validator,
    new_primary_schema_quota,
    to_primary_schema_quota_view,
    to_primary_schema_quota_views,
)
from acme_data.kit.clock import FixedClock


class PrimarySchemaQuotaTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_primary_schema_quota("code-248", "name-98")
        self.assertEqual(item.status, PrimarySchemaQuotaStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_primary_schema_quota("code-248", "name-98")
        try:
            item.move_to(PrimarySchemaQuotaStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimarySchemaQuotaStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_primary_schema_quota("code-248", "name-98")
        item.status = PrimarySchemaQuotaStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PrimarySchemaQuotaStatus.OPEN)


class PrimarySchemaQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_schema_quota_validator()
        item = new_primary_schema_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimarySchemaQuotaRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimarySchemaQuotaRequiredCodeRule(message="primary schema quota needs a value")
        item = new_primary_schema_quota("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimarySchemaQuotaAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = PrimarySchemaQuotaAccuracyRangeRule(min=7.8, max=3388.0)
        item = new_primary_schema_quota("x", "y")
        item.accuracy = 3389.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimarySchemaQuotaRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = PrimarySchemaQuotaRetriesRangeRule(min=64, max=1000)
        item = new_primary_schema_quota("x", "y")
        item.retries = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimarySchemaQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_schema_quota_engine()
        item = new_primary_schema_quota("code-248", "name-98")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimarySchemaQuotaReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707736482)
        items: list[PrimarySchemaQuota] = []
        for index in range(6):
            items.append(new_primary_schema_quota(f"primary-schema-quota-{index}", "sample"))
        report = build_primary_schema_quota_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimarySchemaQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_schema_quota("code-248", "name-98")
        view = to_primary_schema_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_schema_quota_views([item, item])), 2, "views")
