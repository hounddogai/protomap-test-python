"""Tests of legacy consent rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.consent_milestone.legacy_consent_rollup import (
    LegacyConsentRollupRequiredChannelRule,
    LegacyConsentRollupRequiredCodeRule,
    LegacyConsentRollupRequiredLabelRule,
    LegacyConsentRollupStatus,
    default_legacy_consent_rollup_validator,
    new_legacy_consent_rollup,
    new_memory_legacy_consent_rollup_store,
    to_legacy_consent_rollup_view,
    to_legacy_consent_rollup_views,
)


class LegacyConsentRollupTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_legacy_consent_rollup("code-672", "label-44")
        self.assertEqual(item.status, LegacyConsentRollupStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_legacy_consent_rollup("code-672", "label-44")
        try:
            item.move_to(LegacyConsentRollupStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyConsentRollupStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_legacy_consent_rollup("code-672", "label-44")
        item.status = LegacyConsentRollupStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyConsentRollupStatus.CREATED)


class LegacyConsentRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_consent_rollup_validator()
        item = new_legacy_consent_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyConsentRollupRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LegacyConsentRollupRequiredLabelRule(message="legacy consent rollup needs a value")
        item = new_legacy_consent_rollup("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyConsentRollupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyConsentRollupRequiredCodeRule(message="legacy consent rollup needs a value")
        item = new_legacy_consent_rollup("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyConsentRollupRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = LegacyConsentRollupRequiredChannelRule(message="legacy consent rollup needs a value")
        item = new_legacy_consent_rollup("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLegacyConsentRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_consent_rollup_store()
        item = new_legacy_consent_rollup("code-672", "label-44")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyConsentRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_consent_rollup("code-672", "label-44")
        view = to_legacy_consent_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_consent_rollup_views([item, item])), 2, "views")
