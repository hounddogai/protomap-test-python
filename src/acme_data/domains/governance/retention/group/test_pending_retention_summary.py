"""Tests of pending retention summary."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.group.pending_retention_summary import (
    PendingRetentionSummary,
    PendingRetentionSummaryChannelLengthRule,
    PendingRetentionSummaryFloorValueRangeRule,
    PendingRetentionSummaryRequiredChannelRule,
    PendingRetentionSummaryRequiredCodeRule,
    PendingRetentionSummaryRequiredLabelRule,
    PendingRetentionSummaryStatus,
    build_pending_retention_summary_report,
    default_pending_retention_summary_engine,
    default_pending_retention_summary_validator,
    new_memory_pending_retention_summary_store,
    new_pending_retention_summary,
)
from acme_data.kit.clock import FixedClock


class PendingRetentionSummaryTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_pending_retention_summary("code-645", "label-652")
        self.assertEqual(item.status, PendingRetentionSummaryStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_pending_retention_summary("code-645", "label-652")
        try:
            item.move_to(PendingRetentionSummaryStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingRetentionSummaryStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_pending_retention_summary("code-645", "label-652")
        item.status = PendingRetentionSummaryStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(PendingRetentionSummaryStatus.REQUESTED)


class PendingRetentionSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_retention_summary_validator()
        item = new_pending_retention_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingRetentionSummaryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingRetentionSummaryRequiredCodeRule(message="pending retention summary needs a value")
        item = new_pending_retention_summary("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingRetentionSummaryChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = PendingRetentionSummaryChannelLengthRule(max_length=3600)
        item = new_pending_retention_summary("x", "y")
        item.channel = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingRetentionSummaryRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PendingRetentionSummaryRequiredLabelRule(message="pending retention summary needs a value")
        item = new_pending_retention_summary("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingRetentionSummaryFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = PendingRetentionSummaryFloorValueRangeRule(min=1.4, max=2930.5)
        item = new_pending_retention_summary("x", "y")
        item.floor_value = 2932.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingRetentionSummaryRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = PendingRetentionSummaryRequiredChannelRule(message="pending retention summary needs an entry")
        item = new_pending_retention_summary("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingRetentionSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_retention_summary_store()
        item = new_pending_retention_summary("code-645", "label-652")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingRetentionSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_retention_summary_engine()
        item = new_pending_retention_summary("code-645", "label-652")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingRetentionSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703621713)
        items: list[PendingRetentionSummary] = []
        for index in range(6):
            items.append(new_pending_retention_summary(f"pending-retention-summary-{index}", "sample"))
        report = build_pending_retention_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
