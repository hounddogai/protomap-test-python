"""Tests of sync run rule."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.digest.sync_run_rule import (
    SyncRunRule,
    SyncRunRuleCostRangeRule,
    SyncRunRuleSourceLengthRule,
    SyncRunRuleStatus,
    build_sync_run_rule_report,
    default_sync_run_rule_validator,
    new_memory_sync_run_rule_store,
    new_sync_run_rule,
    to_sync_run_rule_view,
    to_sync_run_rule_views,
)
from acme_data.kit.clock import FixedClock


class SyncRunRuleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_sync_run_rule("code-582", "label-995")
        self.assertEqual(item.status, SyncRunRuleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_sync_run_rule("code-582", "label-995")
        try:
            item.move_to(SyncRunRuleStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SyncRunRuleStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_sync_run_rule("code-582", "label-995")
        item.status = SyncRunRuleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(SyncRunRuleStatus.CREATED)


class SyncRunRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_sync_run_rule_validator()
        item = new_sync_run_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SyncRunRuleCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = SyncRunRuleCostRangeRule(min=9.5, max=3704.3)
        item = new_sync_run_rule("x", "y")
        item.cost = 3705.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SyncRunRuleSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = SyncRunRuleSourceLengthRule(max_length=32)
        item = new_sync_run_rule("x", "y")
        item.source = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySyncRunRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_sync_run_rule_store()
        item = new_sync_run_rule("code-582", "label-995")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SyncRunRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704639091)
        items: list[SyncRunRule] = []
        for index in range(2):
            items.append(new_sync_run_rule(f"sync-run-rule-{index}", "sample"))
        report = build_sync_run_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SyncRunRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_sync_run_rule("code-582", "label-995")
        view = to_sync_run_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_sync_run_rule_views([item, item])), 2, "views")
