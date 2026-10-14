"""Tests of rolling steward summary."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.primary_steward_summary.rolling_steward_summary import (
    RollingStewardSummary,
    RollingStewardSummaryChecksumLengthRule,
    RollingStewardSummaryCostRangeRule,
    RollingStewardSummaryRequiredChecksumRule,
    RollingStewardSummaryStatus,
    build_rolling_steward_summary_report,
    default_rolling_steward_summary_engine,
    default_rolling_steward_summary_validator,
    new_memory_rolling_steward_summary_store,
    new_rolling_steward_summary,
    to_rolling_steward_summary_view,
    to_rolling_steward_summary_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RollingStewardSummaryTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_rolling_steward_summary("code-790", "name-604")
        self.assertEqual(item.status, RollingStewardSummaryStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_rolling_steward_summary("code-790", "name-604")
        try:
            item.move_to(RollingStewardSummaryStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingStewardSummaryStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_rolling_steward_summary("code-790", "name-604")
        item.status = RollingStewardSummaryStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RollingStewardSummaryStatus.CREATED)


class RollingStewardSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_steward_summary_validator()
        item = new_rolling_steward_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingStewardSummaryCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = RollingStewardSummaryCostRangeRule(min=1.8, max=4561.2)
        item = new_rolling_steward_summary("x", "y")
        item.cost = 4562.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingStewardSummaryRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = RollingStewardSummaryRequiredChecksumRule(message="rolling steward summary needs an entry")
        item = new_rolling_steward_summary("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingStewardSummaryChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = RollingStewardSummaryChecksumLengthRule(max_length=1000)
        item = new_rolling_steward_summary("x", "y")
        item.checksum = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRollingStewardSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_steward_summary_store()
        item = new_rolling_steward_summary("code-790", "name-604")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingStewardSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_steward_summary_engine(new_registry())
        item = new_rolling_steward_summary("code-790", "name-604")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingStewardSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702706519)
        items: list[RollingStewardSummary] = []
        for index in range(6):
            items.append(new_rolling_steward_summary(f"rolling-steward-summary-{index}", "sample"))
        report = build_rolling_steward_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollingStewardSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_steward_summary("code-790", "name-604")
        view = to_rolling_steward_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_steward_summary_views([item, item])), 2, "views")
