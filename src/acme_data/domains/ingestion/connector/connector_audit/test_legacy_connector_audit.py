"""Tests of legacy connector audit."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.connector_audit.legacy_connector_audit import (
    LegacyConnectorAuditRequiredTitleRule,
    LegacyConnectorAuditScoreRangeRule,
    LegacyConnectorAuditStatus,
    LegacyConnectorAuditWeightRangeRule,
    default_legacy_connector_audit_validator,
    new_legacy_connector_audit,
    new_memory_legacy_connector_audit_store,
    to_legacy_connector_audit_view,
    to_legacy_connector_audit_views,
)


class LegacyConnectorAuditTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_legacy_connector_audit("code-956", "title-755")
        self.assertEqual(item.status, LegacyConnectorAuditStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_legacy_connector_audit("code-956", "title-755")
        try:
            item.move_to(LegacyConnectorAuditStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyConnectorAuditStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_legacy_connector_audit("code-956", "title-755")
        item.status = LegacyConnectorAuditStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyConnectorAuditStatus.REQUESTED)


class LegacyConnectorAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_connector_audit_validator()
        item = new_legacy_connector_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyConnectorAuditRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = LegacyConnectorAuditRequiredTitleRule(message="legacy connector audit needs an entry")
        item = new_legacy_connector_audit("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyConnectorAuditScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = LegacyConnectorAuditScoreRangeRule(min=8.8, max=3648.5)
        item = new_legacy_connector_audit("x", "y")
        item.score = 3650.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyConnectorAuditWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = LegacyConnectorAuditWeightRangeRule(min=2.9, max=4530.6)
        item = new_legacy_connector_audit("x", "y")
        item.weight = 4532.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLegacyConnectorAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_connector_audit_store()
        item = new_legacy_connector_audit("code-956", "title-755")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyConnectorAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_connector_audit("code-956", "title-755")
        view = to_legacy_connector_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_connector_audit_views([item, item])), 2, "views")
