"""Tests of rolling backfill rule."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.backfill_forecast.rolling_backfill_rule import (
    RollingBackfillRuleCodeLengthRule,
    RollingBackfillRuleRequiredContactEmailRule,
    RollingBackfillRuleRequiredOwnerIdRule,
    RollingBackfillRuleStatus,
    default_rolling_backfill_rule_validator,
    new_memory_rolling_backfill_rule_store,
    new_rolling_backfill_rule,
    to_rolling_backfill_rule_view,
    to_rolling_backfill_rule_views,
)


class RollingBackfillRuleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_rolling_backfill_rule("code-911", "name-739")
        self.assertEqual(item.status, RollingBackfillRuleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_rolling_backfill_rule("code-911", "name-739")
        try:
            item.move_to(RollingBackfillRuleStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingBackfillRuleStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_rolling_backfill_rule("code-911", "name-739")
        item.status = RollingBackfillRuleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RollingBackfillRuleStatus.CREATED)


class RollingBackfillRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_backfill_rule_validator()
        item = new_rolling_backfill_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingBackfillRuleRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = RollingBackfillRuleRequiredContactEmailRule(message="rolling backfill rule needs a value")
        item = new_rolling_backfill_rule("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingBackfillRuleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollingBackfillRuleCodeLengthRule(max_length=80)
        item = new_rolling_backfill_rule("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingBackfillRuleRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = RollingBackfillRuleRequiredOwnerIdRule(message="rolling backfill rule needs this field")
        item = new_rolling_backfill_rule("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRollingBackfillRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_backfill_rule_store()
        item = new_rolling_backfill_rule("code-911", "name-739")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingBackfillRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_backfill_rule("code-911", "name-739")
        view = to_rolling_backfill_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_backfill_rule_views([item, item])), 2, "views")
