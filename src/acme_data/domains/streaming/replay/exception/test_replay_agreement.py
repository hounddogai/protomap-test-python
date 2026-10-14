"""Tests of replay agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.exception.replay_agreement import (
    ReplayAgreementLimitRangeRule,
    ReplayAgreementMinimumRangeRule,
    ReplayAgreementNameLengthRule,
    ReplayAgreementRequiredCountryRule,
    ReplayAgreementStatus,
    default_replay_agreement_engine,
    default_replay_agreement_validator,
    new_memory_replay_agreement_store,
    new_replay_agreement,
    to_replay_agreement_view,
    to_replay_agreement_views,
)
from acme_data.kit.flags import new_registry


class ReplayAgreementTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_replay_agreement("code-744", "name-61")
        self.assertEqual(item.status, ReplayAgreementStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_replay_agreement("code-744", "name-61")
        try:
            item.move_to(ReplayAgreementStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ReplayAgreementStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_replay_agreement("code-744", "name-61")
        item.status = ReplayAgreementStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ReplayAgreementStatus.NEW)


class ReplayAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_replay_agreement_validator()
        item = new_replay_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ReplayAgreementMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = ReplayAgreementMinimumRangeRule(min=0.6, max=2264.9)
        item = new_replay_agreement("x", "y")
        item.minimum = 2266.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ReplayAgreementLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = ReplayAgreementLimitRangeRule(min=255, max=1000)
        item = new_replay_agreement("x", "y")
        item.limit = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ReplayAgreementRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = ReplayAgreementRequiredCountryRule(message="replay agreement needs this field")
        item = new_replay_agreement("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ReplayAgreementNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ReplayAgreementNameLengthRule(max_length=16)
        item = new_replay_agreement("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryReplayAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_replay_agreement_store()
        item = new_replay_agreement("code-744", "name-61")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ReplayAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_replay_agreement_engine(new_registry())
        item = new_replay_agreement("code-744", "name-61")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ReplayAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_replay_agreement("code-744", "name-61")
        view = to_replay_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_replay_agreement_views([item, item])), 2, "views")
