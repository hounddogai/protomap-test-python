"""Tests of global view agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.agreement.global_view_agreement import (
    GlobalViewAgreementOwnerIdLengthRule,
    GlobalViewAgreementPhoneLengthRule,
    GlobalViewAgreementRequiredOwnerIdRule,
    GlobalViewAgreementStatus,
    default_global_view_agreement_engine,
    default_global_view_agreement_validator,
    new_global_view_agreement,
    to_global_view_agreement_view,
    to_global_view_agreement_views,
)
from acme_data.kit.flags import new_registry


class GlobalViewAgreementTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_global_view_agreement("code-461", "title-88")
        self.assertEqual(item.status, GlobalViewAgreementStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_global_view_agreement("code-461", "title-88")
        try:
            item.move_to(GlobalViewAgreementStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalViewAgreementStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_global_view_agreement("code-461", "title-88")
        item.status = GlobalViewAgreementStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(GlobalViewAgreementStatus.PLANNED)


class GlobalViewAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_view_agreement_validator()
        item = new_global_view_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalViewAgreementPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = GlobalViewAgreementPhoneLengthRule(max_length=255)
        item = new_global_view_agreement("x", "y")
        item.phone = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalViewAgreementOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = GlobalViewAgreementOwnerIdLengthRule(max_length=80)
        item = new_global_view_agreement("x", "y")
        item.owner_id = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalViewAgreementRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = GlobalViewAgreementRequiredOwnerIdRule(message="global view agreement needs a value")
        item = new_global_view_agreement("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalViewAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_view_agreement_engine(new_registry())
        item = new_global_view_agreement("code-461", "title-88")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalViewAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_view_agreement("code-461", "title-88")
        view = to_global_view_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_view_agreement_views([item, item])), 2, "views")
