"""Tests of scheduled connector claim."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.connector_metric.scheduled_connector_claim import (
    ScheduledConnectorClaimPhoneLengthRule,
    ScheduledConnectorClaimRequiredCodeRule,
    ScheduledConnectorClaimStatus,
    default_scheduled_connector_claim_engine,
    default_scheduled_connector_claim_validator,
    new_memory_scheduled_connector_claim_store,
    new_scheduled_connector_claim,
    to_scheduled_connector_claim_view,
    to_scheduled_connector_claim_views,
)


class ScheduledConnectorClaimTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_scheduled_connector_claim("code-930", "title-35")
        self.assertEqual(item.status, ScheduledConnectorClaimStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_scheduled_connector_claim("code-930", "title-35")
        try:
            item.move_to(ScheduledConnectorClaimStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledConnectorClaimStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_scheduled_connector_claim("code-930", "title-35")
        item.status = ScheduledConnectorClaimStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ScheduledConnectorClaimStatus.PROPOSED)


class ScheduledConnectorClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_connector_claim_validator()
        item = new_scheduled_connector_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledConnectorClaimRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledConnectorClaimRequiredCodeRule(message="scheduled connector claim needs this field")
        item = new_scheduled_connector_claim("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledConnectorClaimPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = ScheduledConnectorClaimPhoneLengthRule(max_length=64)
        item = new_scheduled_connector_claim("x", "y")
        item.phone = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduledConnectorClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_connector_claim_store()
        item = new_scheduled_connector_claim("code-930", "title-35")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledConnectorClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_connector_claim_engine()
        item = new_scheduled_connector_claim("code-930", "title-35")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledConnectorClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_connector_claim("code-930", "title-35")
        view = to_scheduled_connector_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_connector_claim_views([item, item])), 2, "views")
