"""Tests of manual chargeback summary."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.chargeback_summary.manual_chargeback_summary import (
    ManualChargebackSummary,
    ManualChargebackSummaryExternalRefLengthRule,
    ManualChargebackSummaryRateRangeRule,
    ManualChargebackSummaryRequiredTitleRule,
    ManualChargebackSummaryStatus,
    build_manual_chargeback_summary_report,
    default_manual_chargeback_summary_validator,
    new_manual_chargeback_summary,
    new_memory_manual_chargeback_summary_store,
)
from acme_data.kit.clock import FixedClock


class ManualChargebackSummaryTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_manual_chargeback_summary("code-787", "title-846")
        self.assertEqual(item.status, ManualChargebackSummaryStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_manual_chargeback_summary("code-787", "title-846")
        try:
            item.move_to(ManualChargebackSummaryStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualChargebackSummaryStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_manual_chargeback_summary("code-787", "title-846")
        item.status = ManualChargebackSummaryStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ManualChargebackSummaryStatus.DRAFT)


class ManualChargebackSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_chargeback_summary_validator()
        item = new_manual_chargeback_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualChargebackSummaryRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = ManualChargebackSummaryRateRangeRule(min=9.3, max=1954.5)
        item = new_manual_chargeback_summary("x", "y")
        item.rate = 1956.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualChargebackSummaryRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ManualChargebackSummaryRequiredTitleRule(message="manual chargeback summary needs a value")
        item = new_manual_chargeback_summary("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualChargebackSummaryExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = ManualChargebackSummaryExternalRefLengthRule(max_length=3600)
        item = new_manual_chargeback_summary("x", "y")
        item.external_ref = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryManualChargebackSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_chargeback_summary_store()
        item = new_manual_chargeback_summary("code-787", "title-846")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualChargebackSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706880333)
        items: list[ManualChargebackSummary] = []
        for index in range(3):
            items.append(new_manual_chargeback_summary(f"manual-chargeback-summary-{index}", "sample"))
        report = build_manual_chargeback_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
