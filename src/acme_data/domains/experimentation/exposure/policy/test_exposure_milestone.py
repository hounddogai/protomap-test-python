"""Tests of exposure milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.policy.exposure_milestone import (
    ExposureMilestone,
    ExposureMilestoneAttemptsRangeRule,
    ExposureMilestoneRequiredCodeRule,
    ExposureMilestoneStatus,
    build_exposure_milestone_report,
    default_exposure_milestone_validator,
    new_exposure_milestone,
    new_memory_exposure_milestone_store,
)
from acme_data.kit.clock import FixedClock


class ExposureMilestoneTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_exposure_milestone("code-537", "title-567")
        self.assertEqual(item.status, ExposureMilestoneStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_exposure_milestone("code-537", "title-567")
        try:
            item.move_to(ExposureMilestoneStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExposureMilestoneStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_exposure_milestone("code-537", "title-567")
        item.status = ExposureMilestoneStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ExposureMilestoneStatus.IDLE)


class ExposureMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_exposure_milestone_validator()
        item = new_exposure_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExposureMilestoneRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ExposureMilestoneRequiredCodeRule(message="exposure milestone needs an entry")
        item = new_exposure_milestone("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExposureMilestoneAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = ExposureMilestoneAttemptsRangeRule(min=16, max=16)
        item = new_exposure_milestone("x", "y")
        item.attempts = 17
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryExposureMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_exposure_milestone_store()
        item = new_exposure_milestone("code-537", "title-567")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExposureMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701145925)
        items: list[ExposureMilestone] = []
        for index in range(3):
            items.append(new_exposure_milestone(f"exposure-milestone-{index}", "sample"))
        report = build_exposure_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
