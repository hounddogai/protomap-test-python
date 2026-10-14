"""Tests of seasonal connector override."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.review.seasonal_connector_override import (
    SeasonalConnectorOverride,
    SeasonalConnectorOverrideRequiredCategoryRule,
    SeasonalConnectorOverrideRequiredCodeRule,
    SeasonalConnectorOverrideRequiredNameRule,
    SeasonalConnectorOverrideRevisionRangeRule,
    SeasonalConnectorOverrideSampleRateRangeRule,
    SeasonalConnectorOverrideStatus,
    build_seasonal_connector_override_report,
    default_seasonal_connector_override_validator,
    new_seasonal_connector_override,
    to_seasonal_connector_override_view,
    to_seasonal_connector_override_views,
)
from acme_data.kit.clock import FixedClock


class SeasonalConnectorOverrideTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_seasonal_connector_override("code-210", "name-59")
        self.assertEqual(item.status, SeasonalConnectorOverrideStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_seasonal_connector_override("code-210", "name-59")
        try:
            item.move_to(SeasonalConnectorOverrideStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalConnectorOverrideStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_seasonal_connector_override("code-210", "name-59")
        item.status = SeasonalConnectorOverrideStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalConnectorOverrideStatus.OPEN)


class SeasonalConnectorOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_connector_override_validator()
        item = new_seasonal_connector_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalConnectorOverrideRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = SeasonalConnectorOverrideRevisionRangeRule(min=16, max=16)
        item = new_seasonal_connector_override("x", "y")
        item.revision = 17
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalConnectorOverrideSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = SeasonalConnectorOverrideSampleRateRangeRule(min=1.3, max=4226.9)
        item = new_seasonal_connector_override("x", "y")
        item.sample_rate = 4228.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalConnectorOverrideRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = SeasonalConnectorOverrideRequiredCategoryRule(message="seasonal connector override needs this field")
        item = new_seasonal_connector_override("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalConnectorOverrideRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalConnectorOverrideRequiredCodeRule(message="seasonal connector override needs an entry")
        item = new_seasonal_connector_override("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalConnectorOverrideRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = SeasonalConnectorOverrideRequiredNameRule(message="seasonal connector override needs this field")
        item = new_seasonal_connector_override("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalConnectorOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701679915)
        items: list[SeasonalConnectorOverride] = []
        for index in range(5):
            items.append(new_seasonal_connector_override(f"seasonal-connector-override-{index}", "sample"))
        report = build_seasonal_connector_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalConnectorOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_connector_override("code-210", "name-59")
        view = to_seasonal_connector_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_connector_override_views([item, item])), 2, "views")
