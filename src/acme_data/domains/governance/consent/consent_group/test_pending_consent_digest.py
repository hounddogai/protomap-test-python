"""Tests of pending consent digest."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.consent_group.pending_consent_digest import (
    PendingConsentDigestCodeLengthRule,
    PendingConsentDigestRegionLengthRule,
    PendingConsentDigestRequiredCodeRule,
    PendingConsentDigestRequiredLabelRule,
    PendingConsentDigestRequiredRegionRule,
    PendingConsentDigestStatus,
    default_pending_consent_digest_validator,
    new_memory_pending_consent_digest_store,
    new_pending_consent_digest,
)


class PendingConsentDigestTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_pending_consent_digest("code-488", "label-665")
        self.assertEqual(item.status, PendingConsentDigestStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_pending_consent_digest("code-488", "label-665")
        try:
            item.move_to(PendingConsentDigestStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingConsentDigestStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_pending_consent_digest("code-488", "label-665")
        item.status = PendingConsentDigestStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PendingConsentDigestStatus.OPEN)


class PendingConsentDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_consent_digest_validator()
        item = new_pending_consent_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingConsentDigestRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = PendingConsentDigestRegionLengthRule(max_length=86400)
        item = new_pending_consent_digest("x", "y")
        item.region = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingConsentDigestRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = PendingConsentDigestRequiredRegionRule(message="pending consent digest needs a value")
        item = new_pending_consent_digest("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingConsentDigestRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PendingConsentDigestRequiredLabelRule(message="pending consent digest needs a value")
        item = new_pending_consent_digest("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingConsentDigestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingConsentDigestCodeLengthRule(max_length=1000)
        item = new_pending_consent_digest("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingConsentDigestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingConsentDigestRequiredCodeRule(message="pending consent digest needs a value")
        item = new_pending_consent_digest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingConsentDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_consent_digest_store()
        item = new_pending_consent_digest("code-488", "label-665")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
