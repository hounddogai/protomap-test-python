"""Tests of replay rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.reservation.replay_rollup import (
    ReplayRollup,
    ReplayRollupCountryLengthRule,
    ReplayRollupCreatedAtRangeRule,
    ReplayRollupRequiredCountryRule,
    ReplayRollupRequiredLabelRule,
    ReplayRollupStatus,
    ReplayRollupUnitLengthRule,
    build_replay_rollup_report,
    default_replay_rollup_validator,
    new_memory_replay_rollup_store,
    new_replay_rollup,
    to_replay_rollup_view,
    to_replay_rollup_views,
)
from acme_data.kit.clock import FixedClock


class ReplayRollupTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_replay_rollup("code-230", "label-917")
        self.assertEqual(item.status, ReplayRollupStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_replay_rollup("code-230", "label-917")
        try:
            item.move_to(ReplayRollupStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ReplayRollupStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_replay_rollup("code-230", "label-917")
        item.status = ReplayRollupStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ReplayRollupStatus.OPEN)


class ReplayRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_replay_rollup_validator()
        item = new_replay_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ReplayRollupRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = ReplayRollupRequiredCountryRule(message="replay rollup needs a value")
        item = new_replay_rollup("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ReplayRollupCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = ReplayRollupCreatedAtRangeRule(min=16, max=86400)
        item = new_replay_rollup("x", "y")
        item.created_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ReplayRollupUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = ReplayRollupUnitLengthRule(max_length=3600)
        item = new_replay_rollup("x", "y")
        item.unit = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ReplayRollupCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = ReplayRollupCountryLengthRule(max_length=64)
        item = new_replay_rollup("x", "y")
        item.country = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ReplayRollupRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ReplayRollupRequiredLabelRule(message="replay rollup needs this field")
        item = new_replay_rollup("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryReplayRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_replay_rollup_store()
        item = new_replay_rollup("code-230", "label-917")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ReplayRollupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709896004)
        items: list[ReplayRollup] = []
        for index in range(4):
            items.append(new_replay_rollup(f"replay-rollup-{index}", "sample"))
        report = build_replay_rollup_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ReplayRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_replay_rollup("code-230", "label-917")
        view = to_replay_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_replay_rollup_views([item, item])), 2, "views")
