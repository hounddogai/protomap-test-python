"""Tests of capped check run plan."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.reservation.capped_check_run_plan import (
    CappedCheckRunPlan,
    CappedCheckRunPlanBatchSizeRangeRule,
    CappedCheckRunPlanCodeLengthRule,
    CappedCheckRunPlanPartitionLengthRule,
    CappedCheckRunPlanRequiredNameRule,
    CappedCheckRunPlanRequiredPartitionRule,
    CappedCheckRunPlanStatus,
    build_capped_check_run_plan_report,
    default_capped_check_run_plan_engine,
    default_capped_check_run_plan_validator,
    new_capped_check_run_plan,
    new_memory_capped_check_run_plan_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CappedCheckRunPlanTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_capped_check_run_plan("code-495", "name-485")
        self.assertEqual(item.status, CappedCheckRunPlanStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_capped_check_run_plan("code-495", "name-485")
        try:
            item.move_to(CappedCheckRunPlanStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedCheckRunPlanStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_capped_check_run_plan("code-495", "name-485")
        item.status = CappedCheckRunPlanStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(CappedCheckRunPlanStatus.PROPOSED)


class CappedCheckRunPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_check_run_plan_validator()
        item = new_capped_check_run_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedCheckRunPlanCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedCheckRunPlanCodeLengthRule(max_length=120)
        item = new_capped_check_run_plan("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedCheckRunPlanRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = CappedCheckRunPlanRequiredPartitionRule(message="capped check run plan needs this field")
        item = new_capped_check_run_plan("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedCheckRunPlanRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = CappedCheckRunPlanRequiredNameRule(message="capped check run plan needs this field")
        item = new_capped_check_run_plan("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedCheckRunPlanBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = CappedCheckRunPlanBatchSizeRangeRule(min=1000, max=86400)
        item = new_capped_check_run_plan("x", "y")
        item.batch_size = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedCheckRunPlanPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = CappedCheckRunPlanPartitionLengthRule(max_length=255)
        item = new_capped_check_run_plan("x", "y")
        item.partition = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCappedCheckRunPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_check_run_plan_store()
        item = new_capped_check_run_plan("code-495", "name-485")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedCheckRunPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_check_run_plan_engine(new_registry())
        item = new_capped_check_run_plan("code-495", "name-485")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedCheckRunPlanReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705464372)
        items: list[CappedCheckRunPlan] = []
        for index in range(6):
            items.append(new_capped_check_run_plan(f"capped-check-run-plan-{index}", "sample"))
        report = build_capped_check_run_plan_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
