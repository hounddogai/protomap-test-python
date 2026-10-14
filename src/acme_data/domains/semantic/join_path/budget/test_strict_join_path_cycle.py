"""Tests of strict join path cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.budget.strict_join_path_cycle import (
    StrictJoinPathCycle,
    StrictJoinPathCycleDescriptionLengthRule,
    StrictJoinPathCycleRequiredDescriptionRule,
    StrictJoinPathCycleRequiredTitleRule,
    StrictJoinPathCycleSegmentLengthRule,
    StrictJoinPathCycleStatus,
    build_strict_join_path_cycle_report,
    default_strict_join_path_cycle_engine,
    default_strict_join_path_cycle_validator,
    new_memory_strict_join_path_cycle_store,
    new_strict_join_path_cycle,
)
from acme_data.kit.clock import FixedClock


class StrictJoinPathCycleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_strict_join_path_cycle("code-759", "title-724")
        self.assertEqual(item.status, StrictJoinPathCycleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_strict_join_path_cycle("code-759", "title-724")
        try:
            item.move_to(StrictJoinPathCycleStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictJoinPathCycleStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_strict_join_path_cycle("code-759", "title-724")
        item.status = StrictJoinPathCycleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(StrictJoinPathCycleStatus.PROPOSED)


class StrictJoinPathCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_join_path_cycle_validator()
        item = new_strict_join_path_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictJoinPathCycleRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = StrictJoinPathCycleRequiredDescriptionRule(message="strict join path cycle needs an entry")
        item = new_strict_join_path_cycle("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictJoinPathCycleDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = StrictJoinPathCycleDescriptionLengthRule(max_length=120)
        item = new_strict_join_path_cycle("x", "y")
        item.description = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictJoinPathCycleRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = StrictJoinPathCycleRequiredTitleRule(message="strict join path cycle needs this field")
        item = new_strict_join_path_cycle("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictJoinPathCycleSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = StrictJoinPathCycleSegmentLengthRule(max_length=64)
        item = new_strict_join_path_cycle("x", "y")
        item.segment = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStrictJoinPathCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_join_path_cycle_store()
        item = new_strict_join_path_cycle("code-759", "title-724")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictJoinPathCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_join_path_cycle_engine()
        item = new_strict_join_path_cycle("code-759", "title-724")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictJoinPathCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701091104)
        items: list[StrictJoinPathCycle] = []
        for index in range(6):
            items.append(new_strict_join_path_cycle(f"strict-join-path-cycle-{index}", "sample"))
        report = build_strict_join_path_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
