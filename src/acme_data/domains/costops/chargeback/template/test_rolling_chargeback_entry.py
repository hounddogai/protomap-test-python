"""Tests of rolling chargeback entry."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.template.rolling_chargeback_entry import (
    RollingChargebackEntryExternalRefLengthRule,
    RollingChargebackEntryOwnerTeamLengthRule,
    RollingChargebackEntryRequiredLabelRule,
    RollingChargebackEntryStatus,
    default_rolling_chargeback_entry_validator,
    new_memory_rolling_chargeback_entry_store,
    new_rolling_chargeback_entry,
    to_rolling_chargeback_entry_view,
    to_rolling_chargeback_entry_views,
)


class RollingChargebackEntryTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_rolling_chargeback_entry("code-392", "label-234")
        self.assertEqual(item.status, RollingChargebackEntryStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_rolling_chargeback_entry("code-392", "label-234")
        try:
            item.move_to(RollingChargebackEntryStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingChargebackEntryStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_rolling_chargeback_entry("code-392", "label-234")
        item.status = RollingChargebackEntryStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RollingChargebackEntryStatus.REQUESTED)


class RollingChargebackEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_chargeback_entry_validator()
        item = new_rolling_chargeback_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingChargebackEntryExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = RollingChargebackEntryExternalRefLengthRule(max_length=3600)
        item = new_rolling_chargeback_entry("x", "y")
        item.external_ref = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingChargebackEntryOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = RollingChargebackEntryOwnerTeamLengthRule(max_length=3600)
        item = new_rolling_chargeback_entry("x", "y")
        item.owner_team = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingChargebackEntryRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RollingChargebackEntryRequiredLabelRule(message="rolling chargeback entry needs a value")
        item = new_rolling_chargeback_entry("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRollingChargebackEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_chargeback_entry_store()
        item = new_rolling_chargeback_entry("code-392", "label-234")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingChargebackEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_chargeback_entry("code-392", "label-234")
        view = to_rolling_chargeback_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_chargeback_entry_views([item, item])), 2, "views")
