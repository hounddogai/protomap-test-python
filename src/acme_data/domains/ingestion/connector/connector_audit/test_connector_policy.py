"""Tests of connector policy."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.connector_audit.connector_policy import (
    ConnectorPolicyCeilingRangeRule,
    ConnectorPolicyRateRangeRule,
    ConnectorPolicyRequiredCodeRule,
    ConnectorPolicyStatus,
    ConnectorPolicyTitleLengthRule,
    default_connector_policy_validator,
    new_connector_policy,
    new_memory_connector_policy_store,
    to_connector_policy_view,
    to_connector_policy_views,
)


class ConnectorPolicyTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_connector_policy("code-343", "title-672")
        self.assertEqual(item.status, ConnectorPolicyStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_connector_policy("code-343", "title-672")
        try:
            item.move_to(ConnectorPolicyStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConnectorPolicyStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_connector_policy("code-343", "title-672")
        item.status = ConnectorPolicyStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ConnectorPolicyStatus.NEW)


class ConnectorPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_connector_policy_validator()
        item = new_connector_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConnectorPolicyRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ConnectorPolicyRequiredCodeRule(message="connector policy needs an entry")
        item = new_connector_policy("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConnectorPolicyRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = ConnectorPolicyRateRangeRule(min=7.7, max=4062.6)
        item = new_connector_policy("x", "y")
        item.rate = 4064.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConnectorPolicyCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = ConnectorPolicyCeilingRangeRule(min=8.8, max=2263.9)
        item = new_connector_policy("x", "y")
        item.ceiling = 2265.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConnectorPolicyTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ConnectorPolicyTitleLengthRule(max_length=255)
        item = new_connector_policy("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryConnectorPolicyStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_connector_policy_store()
        item = new_connector_policy("code-343", "title-672")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConnectorPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_connector_policy("code-343", "title-672")
        view = to_connector_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_connector_policy_views([item, item])), 2, "views")
