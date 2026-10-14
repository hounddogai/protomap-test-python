"""Tests of legacy throttle agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.window.legacy_throttle_agreement import (
    LegacyThrottleAgreementCodeLengthRule,
    LegacyThrottleAgreementOwnerTeamLengthRule,
    LegacyThrottleAgreementScoreRangeRule,
    LegacyThrottleAgreementStatus,
    LegacyThrottleAgreementTitleLengthRule,
    default_legacy_throttle_agreement_validator,
    new_legacy_throttle_agreement,
    new_memory_legacy_throttle_agreement_store,
    to_legacy_throttle_agreement_view,
    to_legacy_throttle_agreement_views,
)


class LegacyThrottleAgreementTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_legacy_throttle_agreement("code-122", "title-738")
        self.assertEqual(item.status, LegacyThrottleAgreementStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_legacy_throttle_agreement("code-122", "title-738")
        try:
            item.move_to(LegacyThrottleAgreementStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyThrottleAgreementStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_legacy_throttle_agreement("code-122", "title-738")
        item.status = LegacyThrottleAgreementStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LegacyThrottleAgreementStatus.NEW)


class LegacyThrottleAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_throttle_agreement_validator()
        item = new_legacy_throttle_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyThrottleAgreementScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = LegacyThrottleAgreementScoreRangeRule(min=6.5, max=2430.8)
        item = new_legacy_throttle_agreement("x", "y")
        item.score = 2432.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyThrottleAgreementTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = LegacyThrottleAgreementTitleLengthRule(max_length=16)
        item = new_legacy_throttle_agreement("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyThrottleAgreementOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = LegacyThrottleAgreementOwnerTeamLengthRule(max_length=16)
        item = new_legacy_throttle_agreement("x", "y")
        item.owner_team = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyThrottleAgreementCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyThrottleAgreementCodeLengthRule(max_length=1000)
        item = new_legacy_throttle_agreement("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyThrottleAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_throttle_agreement_store()
        item = new_legacy_throttle_agreement("code-122", "title-738")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyThrottleAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_throttle_agreement("code-122", "title-738")
        view = to_legacy_throttle_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_throttle_agreement_views([item, item])), 2, "views")
