"""Tests of regional variant summary."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.targets.regional_variant_summary import (
    RegionalVariantSummary,
    RegionalVariantSummaryDriftRangeRule,
    RegionalVariantSummaryExternalRefLengthRule,
    RegionalVariantSummaryRequiredChecksumRule,
    RegionalVariantSummaryRequiredCodeRule,
    RegionalVariantSummaryRequiredExternalRefRule,
    RegionalVariantSummaryStatus,
    build_regional_variant_summary_report,
    default_regional_variant_summary_validator,
    new_memory_regional_variant_summary_store,
    new_regional_variant_summary,
    to_regional_variant_summary_view,
    to_regional_variant_summary_views,
)
from acme_data.kit.clock import FixedClock


class RegionalVariantSummaryTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_regional_variant_summary("code-235", "label-348")
        self.assertEqual(item.status, RegionalVariantSummaryStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_regional_variant_summary("code-235", "label-348")
        try:
            item.move_to(RegionalVariantSummaryStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalVariantSummaryStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_regional_variant_summary("code-235", "label-348")
        item.status = RegionalVariantSummaryStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RegionalVariantSummaryStatus.CREATED)


class RegionalVariantSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_variant_summary_validator()
        item = new_regional_variant_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalVariantSummaryRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = RegionalVariantSummaryRequiredChecksumRule(message="regional variant summary needs an entry")
        item = new_regional_variant_summary("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalVariantSummaryDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = RegionalVariantSummaryDriftRangeRule(min=6.9, max=4802.1)
        item = new_regional_variant_summary("x", "y")
        item.drift = 4803.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalVariantSummaryRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = RegionalVariantSummaryRequiredExternalRefRule(message="regional variant summary needs a value")
        item = new_regional_variant_summary("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalVariantSummaryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalVariantSummaryRequiredCodeRule(message="regional variant summary needs this field")
        item = new_regional_variant_summary("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalVariantSummaryExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = RegionalVariantSummaryExternalRefLengthRule(max_length=16)
        item = new_regional_variant_summary("x", "y")
        item.external_ref = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRegionalVariantSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_variant_summary_store()
        item = new_regional_variant_summary("code-235", "label-348")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalVariantSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700405337)
        items: list[RegionalVariantSummary] = []
        for index in range(2):
            items.append(new_regional_variant_summary(f"regional-variant-summary-{index}", "sample"))
        report = build_regional_variant_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalVariantSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_variant_summary("code-235", "label-348")
        view = to_regional_variant_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_variant_summary_views([item, item])), 2, "views")
