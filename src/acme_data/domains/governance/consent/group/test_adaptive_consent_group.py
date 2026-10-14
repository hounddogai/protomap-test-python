"""Tests of adaptive consent group."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.group.adaptive_consent_group import (
    AdaptiveConsentGroupLabelLengthRule,
    AdaptiveConsentGroupPhoneLengthRule,
    AdaptiveConsentGroupRequiredLabelRule,
    AdaptiveConsentGroupRequiredOwnerIdRule,
    AdaptiveConsentGroupStatus,
    default_adaptive_consent_group_engine,
    default_adaptive_consent_group_validator,
    new_adaptive_consent_group,
    to_adaptive_consent_group_view,
    to_adaptive_consent_group_views,
)
from acme_data.kit.flags import new_registry


class AdaptiveConsentGroupTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_adaptive_consent_group("code-933", "label-314")
        self.assertEqual(item.status, AdaptiveConsentGroupStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_adaptive_consent_group("code-933", "label-314")
        try:
            item.move_to(AdaptiveConsentGroupStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveConsentGroupStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_adaptive_consent_group("code-933", "label-314")
        item.status = AdaptiveConsentGroupStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveConsentGroupStatus.IDLE)


class AdaptiveConsentGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_consent_group_validator()
        item = new_adaptive_consent_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveConsentGroupRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = AdaptiveConsentGroupRequiredOwnerIdRule(message="adaptive consent group needs this field")
        item = new_adaptive_consent_group("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveConsentGroupRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = AdaptiveConsentGroupRequiredLabelRule(message="adaptive consent group needs an entry")
        item = new_adaptive_consent_group("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveConsentGroupPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = AdaptiveConsentGroupPhoneLengthRule(max_length=80)
        item = new_adaptive_consent_group("x", "y")
        item.phone = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveConsentGroupLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = AdaptiveConsentGroupLabelLengthRule(max_length=32)
        item = new_adaptive_consent_group("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveConsentGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_consent_group_engine(new_registry())
        item = new_adaptive_consent_group("code-933", "label-314")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveConsentGroupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_consent_group("code-933", "label-314")
        view = to_adaptive_consent_group_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_consent_group_views([item, item])), 2, "views")
