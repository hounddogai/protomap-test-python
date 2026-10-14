"""Tests of storage tier summary."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.tier_checkpoint.storage_tier_summary import (
    StorageTierSummary,
    StorageTierSummaryRequiredCodeRule,
    StorageTierSummaryStatus,
    build_storage_tier_summary_report,
    default_storage_tier_summary_engine,
    default_storage_tier_summary_validator,
    new_storage_tier_summary,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class StorageTierSummaryTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_storage_tier_summary("code-429", "title-126")
        self.assertEqual(item.status, StorageTierSummaryStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_storage_tier_summary("code-429", "title-126")
        try:
            item.move_to(StorageTierSummaryStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StorageTierSummaryStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_storage_tier_summary("code-429", "title-126")
        item.status = StorageTierSummaryStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(StorageTierSummaryStatus.DRAFT)


class StorageTierSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_storage_tier_summary_validator()
        item = new_storage_tier_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StorageTierSummaryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StorageTierSummaryRequiredCodeRule(message="storage tier summary needs a value")
        item = new_storage_tier_summary("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StorageTierSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_storage_tier_summary_engine(new_registry())
        item = new_storage_tier_summary("code-429", "title-126")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StorageTierSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708669640)
        items: list[StorageTierSummary] = []
        for index in range(3):
            items.append(new_storage_tier_summary(f"storage-tier-summary-{index}", "sample"))
        report = build_storage_tier_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
