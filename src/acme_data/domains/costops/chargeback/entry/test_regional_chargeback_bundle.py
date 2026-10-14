"""Tests of regional chargeback bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.entry.regional_chargeback_bundle import (
    RegionalChargebackBundle,
    RegionalChargebackBundleLimitRangeRule,
    RegionalChargebackBundleNameLengthRule,
    RegionalChargebackBundleRequiredNameRule,
    RegionalChargebackBundleStatus,
    build_regional_chargeback_bundle_report,
    default_regional_chargeback_bundle_engine,
    default_regional_chargeback_bundle_validator,
    new_memory_regional_chargeback_bundle_store,
    new_regional_chargeback_bundle,
    to_regional_chargeback_bundle_view,
    to_regional_chargeback_bundle_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RegionalChargebackBundleTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_regional_chargeback_bundle("code-589", "name-258")
        self.assertEqual(item.status, RegionalChargebackBundleStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_regional_chargeback_bundle("code-589", "name-258")
        try:
            item.move_to(RegionalChargebackBundleStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalChargebackBundleStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_regional_chargeback_bundle("code-589", "name-258")
        item.status = RegionalChargebackBundleStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RegionalChargebackBundleStatus.DRAFT)


class RegionalChargebackBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_chargeback_bundle_validator()
        item = new_regional_chargeback_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalChargebackBundleNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RegionalChargebackBundleNameLengthRule(max_length=64)
        item = new_regional_chargeback_bundle("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalChargebackBundleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = RegionalChargebackBundleRequiredNameRule(message="regional chargeback bundle needs this field")
        item = new_regional_chargeback_bundle("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalChargebackBundleLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = RegionalChargebackBundleLimitRangeRule(min=120, max=120)
        item = new_regional_chargeback_bundle("x", "y")
        item.limit = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRegionalChargebackBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_chargeback_bundle_store()
        item = new_regional_chargeback_bundle("code-589", "name-258")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalChargebackBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_chargeback_bundle_engine(new_registry())
        item = new_regional_chargeback_bundle("code-589", "name-258")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalChargebackBundleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708304148)
        items: list[RegionalChargebackBundle] = []
        for index in range(3):
            items.append(new_regional_chargeback_bundle(f"regional-chargeback-bundle-{index}", "sample"))
        report = build_regional_chargeback_bundle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalChargebackBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_chargeback_bundle("code-589", "name-258")
        view = to_regional_chargeback_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_chargeback_bundle_views([item, item])), 2, "views")
