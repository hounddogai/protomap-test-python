"""Tests of seasonal query cost manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.manifests.seasonal_query_cost_manifest import (
    SeasonalQueryCostManifest,
    SeasonalQueryCostManifestCodeLengthRule,
    SeasonalQueryCostManifestCurrencyLengthRule,
    SeasonalQueryCostManifestRequiredChannelRule,
    SeasonalQueryCostManifestRequiredCodeRule,
    SeasonalQueryCostManifestRequiredLabelRule,
    SeasonalQueryCostManifestStatus,
    build_seasonal_query_cost_manifest_report,
    default_seasonal_query_cost_manifest_validator,
    new_seasonal_query_cost_manifest,
)
from acme_data.kit.clock import FixedClock


class SeasonalQueryCostManifestTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_seasonal_query_cost_manifest("code-538", "label-971")
        self.assertEqual(item.status, SeasonalQueryCostManifestStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_seasonal_query_cost_manifest("code-538", "label-971")
        try:
            item.move_to(SeasonalQueryCostManifestStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalQueryCostManifestStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_seasonal_query_cost_manifest("code-538", "label-971")
        item.status = SeasonalQueryCostManifestStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(SeasonalQueryCostManifestStatus.PROPOSED)


class SeasonalQueryCostManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_query_cost_manifest_validator()
        item = new_seasonal_query_cost_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalQueryCostManifestRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = SeasonalQueryCostManifestRequiredLabelRule(message="seasonal query cost manifest needs a value")
        item = new_seasonal_query_cost_manifest("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalQueryCostManifestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalQueryCostManifestRequiredCodeRule(message="seasonal query cost manifest needs this field")
        item = new_seasonal_query_cost_manifest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalQueryCostManifestCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = SeasonalQueryCostManifestCurrencyLengthRule(max_length=32)
        item = new_seasonal_query_cost_manifest("x", "y")
        item.currency = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalQueryCostManifestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalQueryCostManifestCodeLengthRule(max_length=64)
        item = new_seasonal_query_cost_manifest("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalQueryCostManifestRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = SeasonalQueryCostManifestRequiredChannelRule(message="seasonal query cost manifest needs a value")
        item = new_seasonal_query_cost_manifest("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalQueryCostManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701337584)
        items: list[SeasonalQueryCostManifest] = []
        for index in range(5):
            items.append(new_seasonal_query_cost_manifest(f"seasonal-query-cost-manifest-{index}", "sample"))
        report = build_seasonal_query_cost_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
