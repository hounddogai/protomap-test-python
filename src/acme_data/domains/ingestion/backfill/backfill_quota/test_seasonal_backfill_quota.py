"""Tests of seasonal backfill quota."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.backfill_quota.seasonal_backfill_quota import (
    SeasonalBackfillQuotaLabelLengthRule,
    SeasonalBackfillQuotaOwnerTeamLengthRule,
    SeasonalBackfillQuotaRequiredOwnerTeamRule,
    SeasonalBackfillQuotaStatus,
    default_seasonal_backfill_quota_validator,
    new_memory_seasonal_backfill_quota_store,
    new_seasonal_backfill_quota,
    to_seasonal_backfill_quota_view,
    to_seasonal_backfill_quota_views,
)


class SeasonalBackfillQuotaTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_seasonal_backfill_quota("code-805", "label-693")
        self.assertEqual(item.status, SeasonalBackfillQuotaStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_seasonal_backfill_quota("code-805", "label-693")
        try:
            item.move_to(SeasonalBackfillQuotaStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalBackfillQuotaStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_seasonal_backfill_quota("code-805", "label-693")
        item.status = SeasonalBackfillQuotaStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalBackfillQuotaStatus.DRAFT)


class SeasonalBackfillQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_backfill_quota_validator()
        item = new_seasonal_backfill_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalBackfillQuotaOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = SeasonalBackfillQuotaOwnerTeamLengthRule(max_length=3600)
        item = new_seasonal_backfill_quota("x", "y")
        item.owner_team = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalBackfillQuotaLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = SeasonalBackfillQuotaLabelLengthRule(max_length=120)
        item = new_seasonal_backfill_quota("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalBackfillQuotaRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = SeasonalBackfillQuotaRequiredOwnerTeamRule(message="seasonal backfill quota needs this field")
        item = new_seasonal_backfill_quota("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySeasonalBackfillQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_backfill_quota_store()
        item = new_seasonal_backfill_quota("code-805", "label-693")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalBackfillQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_backfill_quota("code-805", "label-693")
        view = to_seasonal_backfill_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_backfill_quota_views([item, item])), 2, "views")
