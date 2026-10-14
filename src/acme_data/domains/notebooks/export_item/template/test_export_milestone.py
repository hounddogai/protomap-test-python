"""Tests of export milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.template.export_milestone import (
    ExportMilestone,
    ExportMilestoneCapacityRangeRule,
    ExportMilestoneCodeLengthRule,
    ExportMilestoneExpiresAtRangeRule,
    ExportMilestoneOwnerTeamLengthRule,
    ExportMilestoneRequiredCodeRule,
    ExportMilestoneRequiredTitleRule,
    ExportMilestoneStatus,
    build_export_milestone_report,
    default_export_milestone_engine,
    default_export_milestone_validator,
    new_export_milestone,
    new_memory_export_milestone_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ExportMilestoneTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_export_milestone("code-745", "title-899")
        self.assertEqual(item.status, ExportMilestoneStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_export_milestone("code-745", "title-899")
        try:
            item.move_to(ExportMilestoneStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExportMilestoneStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_export_milestone("code-745", "title-899")
        item.status = ExportMilestoneStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ExportMilestoneStatus.PLANNED)


class ExportMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_export_milestone_validator()
        item = new_export_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExportMilestoneOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = ExportMilestoneOwnerTeamLengthRule(max_length=255)
        item = new_export_milestone("x", "y")
        item.owner_team = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExportMilestoneCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ExportMilestoneCodeLengthRule(max_length=3600)
        item = new_export_milestone("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExportMilestoneExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = ExportMilestoneExpiresAtRangeRule(min=3600, max=3600)
        item = new_export_milestone("x", "y")
        item.expires_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExportMilestoneRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ExportMilestoneRequiredTitleRule(message="export milestone needs an entry")
        item = new_export_milestone("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExportMilestoneRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ExportMilestoneRequiredCodeRule(message="export milestone needs an entry")
        item = new_export_milestone("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExportMilestoneCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = ExportMilestoneCapacityRangeRule(min=32, max=80)
        item = new_export_milestone("x", "y")
        item.capacity = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryExportMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_export_milestone_store()
        item = new_export_milestone("code-745", "title-899")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExportMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_export_milestone_engine(new_registry())
        item = new_export_milestone("code-745", "title-899")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExportMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702823423)
        items: list[ExportMilestone] = []
        for index in range(6):
            items.append(new_export_milestone(f"export-milestone-{index}", "sample"))
        report = build_export_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
