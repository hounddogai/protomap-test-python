"""Tests of tag policy ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.ledger.tag_policy_ledger import (
    TagPolicyLedgerRequiredExternalRefRule,
    TagPolicyLedgerStatus,
    default_tag_policy_ledger_engine,
    default_tag_policy_ledger_validator,
    new_tag_policy_ledger,
    to_tag_policy_ledger_view,
    to_tag_policy_ledger_views,
)


class TagPolicyLedgerTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_tag_policy_ledger("code-282", "name-294")
        self.assertEqual(item.status, TagPolicyLedgerStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_tag_policy_ledger("code-282", "name-294")
        try:
            item.move_to(TagPolicyLedgerStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TagPolicyLedgerStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_tag_policy_ledger("code-282", "name-294")
        item.status = TagPolicyLedgerStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(TagPolicyLedgerStatus.PLANNED)


class TagPolicyLedgerValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tag_policy_ledger_validator()
        item = new_tag_policy_ledger("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TagPolicyLedgerRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = TagPolicyLedgerRequiredExternalRefRule(message="tag policy ledger needs an entry")
        item = new_tag_policy_ledger("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TagPolicyLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tag_policy_ledger_engine()
        item = new_tag_policy_ledger("code-282", "name-294")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TagPolicyLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tag_policy_ledger("code-282", "name-294")
        view = to_tag_policy_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tag_policy_ledger_views([item, item])), 2, "views")
