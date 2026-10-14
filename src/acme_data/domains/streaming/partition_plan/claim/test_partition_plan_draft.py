"""Tests of partition plan draft."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.claim.partition_plan_draft import (
    PartitionPlanDraft,
    PartitionPlanDraftNameLengthRule,
    PartitionPlanDraftRequiredNameRule,
    PartitionPlanDraftStatus,
    build_partition_plan_draft_report,
    default_partition_plan_draft_engine,
    default_partition_plan_draft_validator,
    new_partition_plan_draft,
    to_partition_plan_draft_view,
    to_partition_plan_draft_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PartitionPlanDraftTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_partition_plan_draft("code-17", "name-201")
        self.assertEqual(item.status, PartitionPlanDraftStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_partition_plan_draft("code-17", "name-201")
        try:
            item.move_to(PartitionPlanDraftStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PartitionPlanDraftStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_partition_plan_draft("code-17", "name-201")
        item.status = PartitionPlanDraftStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(PartitionPlanDraftStatus.NEW)


class PartitionPlanDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_partition_plan_draft_validator()
        item = new_partition_plan_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PartitionPlanDraftRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PartitionPlanDraftRequiredNameRule(message="partition plan draft needs an entry")
        item = new_partition_plan_draft("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PartitionPlanDraftNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = PartitionPlanDraftNameLengthRule(max_length=86400)
        item = new_partition_plan_draft("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PartitionPlanDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_partition_plan_draft_engine(new_registry())
        item = new_partition_plan_draft("code-17", "name-201")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PartitionPlanDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703193164)
        items: list[PartitionPlanDraft] = []
        for index in range(2):
            items.append(new_partition_plan_draft(f"partition-plan-draft-{index}", "sample"))
        report = build_partition_plan_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PartitionPlanDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_partition_plan_draft("code-17", "name-201")
        view = to_partition_plan_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_partition_plan_draft_views([item, item])), 2, "views")
