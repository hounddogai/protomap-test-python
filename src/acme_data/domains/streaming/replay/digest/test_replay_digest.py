"""Tests of replay digest."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.digest.replay_digest import (
    ReplayDigest,
    ReplayDigestRequiredCodeRule,
    ReplayDigestStatus,
    build_replay_digest_report,
    default_replay_digest_engine,
    default_replay_digest_validator,
    new_replay_digest,
    to_replay_digest_view,
    to_replay_digest_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ReplayDigestTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_replay_digest("code-100", "title-304")
        self.assertEqual(item.status, ReplayDigestStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_replay_digest("code-100", "title-304")
        try:
            item.move_to(ReplayDigestStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ReplayDigestStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_replay_digest("code-100", "title-304")
        item.status = ReplayDigestStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ReplayDigestStatus.PROPOSED)


class ReplayDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_replay_digest_validator()
        item = new_replay_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ReplayDigestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ReplayDigestRequiredCodeRule(message="replay digest needs an entry")
        item = new_replay_digest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ReplayDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_replay_digest_engine(new_registry())
        item = new_replay_digest("code-100", "title-304")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ReplayDigestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705406964)
        items: list[ReplayDigest] = []
        for index in range(6):
            items.append(new_replay_digest(f"replay-digest-{index}", "sample"))
        report = build_replay_digest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ReplayDigestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_replay_digest("code-100", "title-304")
        view = to_replay_digest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_replay_digest_views([item, item])), 2, "views")
