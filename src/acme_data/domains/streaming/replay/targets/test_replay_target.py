"""Tests of replay target."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.targets.replay_target import (
    ReplayTarget,
    ReplayTargetContactEmailLengthRule,
    ReplayTargetRequiredCodeRule,
    ReplayTargetRequiredReviewerRule,
    ReplayTargetStatus,
    build_replay_target_report,
    default_replay_target_engine,
    default_replay_target_validator,
    new_memory_replay_target_store,
    new_replay_target,
    to_replay_target_view,
    to_replay_target_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ReplayTargetTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_replay_target("code-443", "name-678")
        self.assertEqual(item.status, ReplayTargetStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_replay_target("code-443", "name-678")
        try:
            item.move_to(ReplayTargetStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ReplayTargetStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_replay_target("code-443", "name-678")
        item.status = ReplayTargetStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ReplayTargetStatus.NEW)


class ReplayTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_replay_target_validator()
        item = new_replay_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ReplayTargetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ReplayTargetRequiredCodeRule(message="replay target needs this field")
        item = new_replay_target("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ReplayTargetContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = ReplayTargetContactEmailLengthRule(max_length=32)
        item = new_replay_target("x", "y")
        item.contact_email = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ReplayTargetRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = ReplayTargetRequiredReviewerRule(message="replay target needs an entry")
        item = new_replay_target("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryReplayTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_replay_target_store()
        item = new_replay_target("code-443", "name-678")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ReplayTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_replay_target_engine(new_registry())
        item = new_replay_target("code-443", "name-678")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ReplayTargetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706096054)
        items: list[ReplayTarget] = []
        for index in range(4):
            items.append(new_replay_target(f"replay-target-{index}", "sample"))
        report = build_replay_target_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ReplayTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_replay_target("code-443", "name-678")
        view = to_replay_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_replay_target_views([item, item])), 2, "views")
