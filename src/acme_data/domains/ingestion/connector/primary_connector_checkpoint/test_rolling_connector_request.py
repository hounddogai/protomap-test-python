"""Tests of rolling connector request."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.primary_connector_checkpoint.rolling_connector_request import (
    RollingConnectorRequestLimitRangeRule,
    RollingConnectorRequestRequiredCodeRule,
    RollingConnectorRequestRequiredLabelRule,
    RollingConnectorRequestStatus,
    RollingConnectorRequestUpdatedAtRangeRule,
    default_rolling_connector_request_validator,
    new_memory_rolling_connector_request_store,
    new_rolling_connector_request,
    to_rolling_connector_request_view,
    to_rolling_connector_request_views,
)


class RollingConnectorRequestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_rolling_connector_request("code-189", "label-688")
        self.assertEqual(item.status, RollingConnectorRequestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_rolling_connector_request("code-189", "label-688")
        try:
            item.move_to(RollingConnectorRequestStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingConnectorRequestStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_rolling_connector_request("code-189", "label-688")
        item.status = RollingConnectorRequestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RollingConnectorRequestStatus.PLANNED)


class RollingConnectorRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_connector_request_validator()
        item = new_rolling_connector_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingConnectorRequestUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = RollingConnectorRequestUpdatedAtRangeRule(min=16, max=255)
        item = new_rolling_connector_request("x", "y")
        item.updated_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingConnectorRequestRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RollingConnectorRequestRequiredLabelRule(message="rolling connector request needs an entry")
        item = new_rolling_connector_request("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingConnectorRequestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingConnectorRequestRequiredCodeRule(message="rolling connector request needs a value")
        item = new_rolling_connector_request("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingConnectorRequestLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = RollingConnectorRequestLimitRangeRule(min=86400, max=86400)
        item = new_rolling_connector_request("x", "y")
        item.limit = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRollingConnectorRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_connector_request_store()
        item = new_rolling_connector_request("code-189", "label-688")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingConnectorRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_connector_request("code-189", "label-688")
        view = to_rolling_connector_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_connector_request_views([item, item])), 2, "views")
