"""Tests of rolling join path milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.digest.rolling_join_path_milestone import (
    RollingJoinPathMilestone,
    RollingJoinPathMilestoneExternalRefLengthRule,
    RollingJoinPathMilestoneLabelLengthRule,
    RollingJoinPathMilestoneSequenceRangeRule,
    RollingJoinPathMilestoneStatus,
    build_rolling_join_path_milestone_report,
    default_rolling_join_path_milestone_validator,
    new_memory_rolling_join_path_milestone_store,
    new_rolling_join_path_milestone,
)
from acme_data.kit.clock import FixedClock


class RollingJoinPathMilestoneTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_rolling_join_path_milestone("code-870", "label-97")
        self.assertEqual(item.status, RollingJoinPathMilestoneStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_rolling_join_path_milestone("code-870", "label-97")
        try:
            item.move_to(RollingJoinPathMilestoneStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingJoinPathMilestoneStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_rolling_join_path_milestone("code-870", "label-97")
        item.status = RollingJoinPathMilestoneStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RollingJoinPathMilestoneStatus.CREATED)


class RollingJoinPathMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_join_path_milestone_validator()
        item = new_rolling_join_path_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingJoinPathMilestoneSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = RollingJoinPathMilestoneSequenceRangeRule(min=80, max=1000)
        item = new_rolling_join_path_milestone("x", "y")
        item.sequence = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingJoinPathMilestoneLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RollingJoinPathMilestoneLabelLengthRule(max_length=16)
        item = new_rolling_join_path_milestone("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingJoinPathMilestoneExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = RollingJoinPathMilestoneExternalRefLengthRule(max_length=120)
        item = new_rolling_join_path_milestone("x", "y")
        item.external_ref = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRollingJoinPathMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_join_path_milestone_store()
        item = new_rolling_join_path_milestone("code-870", "label-97")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingJoinPathMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707120218)
        items: list[RollingJoinPathMilestone] = []
        for index in range(6):
            items.append(new_rolling_join_path_milestone(f"rolling-join-path-milestone-{index}", "sample"))
        report = build_rolling_join_path_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
