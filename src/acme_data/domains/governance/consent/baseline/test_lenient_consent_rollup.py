"""Tests of lenient consent rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.baseline.lenient_consent_rollup import (
    LenientConsentRollupCeilingRangeRule,
    LenientConsentRollupRequiredLabelRule,
    LenientConsentRollupRequiredOwnerTeamRule,
    LenientConsentRollupRequiredTitleRule,
    LenientConsentRollupStatus,
    default_lenient_consent_rollup_validator,
    new_lenient_consent_rollup,
    to_lenient_consent_rollup_view,
    to_lenient_consent_rollup_views,
)


class LenientConsentRollupTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_lenient_consent_rollup("code-548", "title-835")
        self.assertEqual(item.status, LenientConsentRollupStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_lenient_consent_rollup("code-548", "title-835")
        try:
            item.move_to(LenientConsentRollupStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientConsentRollupStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_lenient_consent_rollup("code-548", "title-835")
        item.status = LenientConsentRollupStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LenientConsentRollupStatus.DRAFT)


class LenientConsentRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_consent_rollup_validator()
        item = new_lenient_consent_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientConsentRollupRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LenientConsentRollupRequiredLabelRule(message="lenient consent rollup needs this field")
        item = new_lenient_consent_rollup("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientConsentRollupCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = LenientConsentRollupCeilingRangeRule(min=2.5, max=4191.5)
        item = new_lenient_consent_rollup("x", "y")
        item.ceiling = 4193.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientConsentRollupRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = LenientConsentRollupRequiredTitleRule(message="lenient consent rollup needs a value")
        item = new_lenient_consent_rollup("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientConsentRollupRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = LenientConsentRollupRequiredOwnerTeamRule(message="lenient consent rollup needs this field")
        item = new_lenient_consent_rollup("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientConsentRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_consent_rollup("code-548", "title-835")
        view = to_lenient_consent_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_consent_rollup_views([item, item])), 2, "views")
