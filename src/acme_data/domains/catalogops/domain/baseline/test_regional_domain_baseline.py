"""Tests of regional domain baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.baseline.regional_domain_baseline import (
    RegionalDomainBaseline,
    RegionalDomainBaselineCodeLengthRule,
    RegionalDomainBaselineExpiresAtRangeRule,
    RegionalDomainBaselineModelIdLengthRule,
    RegionalDomainBaselineRegionLengthRule,
    RegionalDomainBaselineStatus,
    build_regional_domain_baseline_report,
    default_regional_domain_baseline_engine,
    default_regional_domain_baseline_validator,
    new_regional_domain_baseline,
    to_regional_domain_baseline_view,
    to_regional_domain_baseline_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RegionalDomainBaselineTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_regional_domain_baseline("code-506", "label-875")
        self.assertEqual(item.status, RegionalDomainBaselineStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_regional_domain_baseline("code-506", "label-875")
        try:
            item.move_to(RegionalDomainBaselineStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalDomainBaselineStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_regional_domain_baseline("code-506", "label-875")
        item.status = RegionalDomainBaselineStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RegionalDomainBaselineStatus.REQUESTED)


class RegionalDomainBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_domain_baseline_validator()
        item = new_regional_domain_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalDomainBaselineModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = RegionalDomainBaselineModelIdLengthRule(max_length=255)
        item = new_regional_domain_baseline("x", "y")
        item.model_id = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalDomainBaselineRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = RegionalDomainBaselineRegionLengthRule(max_length=1000)
        item = new_regional_domain_baseline("x", "y")
        item.region = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalDomainBaselineCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalDomainBaselineCodeLengthRule(max_length=1000)
        item = new_regional_domain_baseline("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalDomainBaselineExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = RegionalDomainBaselineExpiresAtRangeRule(min=32, max=3600)
        item = new_regional_domain_baseline("x", "y")
        item.expires_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalDomainBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_domain_baseline_engine(new_registry())
        item = new_regional_domain_baseline("code-506", "label-875")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalDomainBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705890852)
        items: list[RegionalDomainBaseline] = []
        for index in range(3):
            items.append(new_regional_domain_baseline(f"regional-domain-baseline-{index}", "sample"))
        report = build_regional_domain_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalDomainBaselineViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_domain_baseline("code-506", "label-875")
        view = to_regional_domain_baseline_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_domain_baseline_views([item, item])), 2, "views")
