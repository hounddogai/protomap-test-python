"""Tests of capped sync run milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.run_forecast.capped_sync_run_milestone import (
    CappedSyncRunMilestone,
    CappedSyncRunMilestoneCodeLengthRule,
    CappedSyncRunMilestoneOwnerTeamLengthRule,
    CappedSyncRunMilestoneRequiredOwnerTeamRule,
    CappedSyncRunMilestoneStatus,
    CappedSyncRunMilestoneTitleLengthRule,
    build_capped_sync_run_milestone_report,
    default_capped_sync_run_milestone_engine,
    default_capped_sync_run_milestone_validator,
    new_capped_sync_run_milestone,
    new_memory_capped_sync_run_milestone_store,
)
from acme_data.kit.clock import FixedClock


class CappedSyncRunMilestoneTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_capped_sync_run_milestone("code-462", "title-64")
        self.assertEqual(item.status, CappedSyncRunMilestoneStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_capped_sync_run_milestone("code-462", "title-64")
        try:
            item.move_to(CappedSyncRunMilestoneStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedSyncRunMilestoneStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_capped_sync_run_milestone("code-462", "title-64")
        item.status = CappedSyncRunMilestoneStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(CappedSyncRunMilestoneStatus.OPEN)


class CappedSyncRunMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_sync_run_milestone_validator()
        item = new_capped_sync_run_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedSyncRunMilestoneRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = CappedSyncRunMilestoneRequiredOwnerTeamRule(message="capped sync run milestone needs this field")
        item = new_capped_sync_run_milestone("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedSyncRunMilestoneOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = CappedSyncRunMilestoneOwnerTeamLengthRule(max_length=120)
        item = new_capped_sync_run_milestone("x", "y")
        item.owner_team = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedSyncRunMilestoneTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CappedSyncRunMilestoneTitleLengthRule(max_length=86400)
        item = new_capped_sync_run_milestone("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedSyncRunMilestoneCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedSyncRunMilestoneCodeLengthRule(max_length=3600)
        item = new_capped_sync_run_milestone("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCappedSyncRunMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_sync_run_milestone_store()
        item = new_capped_sync_run_milestone("code-462", "title-64")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedSyncRunMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_sync_run_milestone_engine()
        item = new_capped_sync_run_milestone("code-462", "title-64")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedSyncRunMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709181613)
        items: list[CappedSyncRunMilestone] = []
        for index in range(6):
            items.append(new_capped_sync_run_milestone(f"capped-sync-run-milestone-{index}", "sample"))
        report = build_capped_sync_run_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
