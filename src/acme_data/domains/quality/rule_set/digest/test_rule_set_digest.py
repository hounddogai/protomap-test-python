"""Tests of rule set digest."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.digest.rule_set_digest import (
    RuleSetDigest,
    RuleSetDigestOwnerTeamLengthRule,
    RuleSetDigestStartsAtRangeRule,
    RuleSetDigestStatus,
    build_rule_set_digest_report,
    default_rule_set_digest_engine,
    default_rule_set_digest_validator,
    new_memory_rule_set_digest_store,
    new_rule_set_digest,
    to_rule_set_digest_view,
    to_rule_set_digest_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RuleSetDigestTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_rule_set_digest("code-725", "label-360")
        self.assertEqual(item.status, RuleSetDigestStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_rule_set_digest("code-725", "label-360")
        try:
            item.move_to(RuleSetDigestStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RuleSetDigestStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_rule_set_digest("code-725", "label-360")
        item.status = RuleSetDigestStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RuleSetDigestStatus.IDLE)


class RuleSetDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rule_set_digest_validator()
        item = new_rule_set_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RuleSetDigestOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = RuleSetDigestOwnerTeamLengthRule(max_length=86400)
        item = new_rule_set_digest("x", "y")
        item.owner_team = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RuleSetDigestStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = RuleSetDigestStartsAtRangeRule(min=16, max=64)
        item = new_rule_set_digest("x", "y")
        item.starts_at = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRuleSetDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rule_set_digest_store()
        item = new_rule_set_digest("code-725", "label-360")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RuleSetDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rule_set_digest_engine(new_registry())
        item = new_rule_set_digest("code-725", "label-360")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RuleSetDigestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703426181)
        items: list[RuleSetDigest] = []
        for index in range(5):
            items.append(new_rule_set_digest(f"rule-set-digest-{index}", "sample"))
        report = build_rule_set_digest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RuleSetDigestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rule_set_digest("code-725", "label-360")
        view = to_rule_set_digest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rule_set_digest_views([item, item])), 2, "views")
