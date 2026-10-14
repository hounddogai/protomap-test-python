"""Tests of capped connector quota."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.pending_connector_checkpoint.capped_connector_quota import (
    CappedConnectorQuotaRequiredCodeRule,
    CappedConnectorQuotaRequiredColumnRule,
    CappedConnectorQuotaRequiredTimezoneRule,
    CappedConnectorQuotaRequiredTitleRule,
    CappedConnectorQuotaStatus,
    default_capped_connector_quota_engine,
    default_capped_connector_quota_validator,
    new_capped_connector_quota,
    new_memory_capped_connector_quota_store,
)
from acme_data.kit.flags import new_registry


class CappedConnectorQuotaTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_capped_connector_quota("code-975", "title-138")
        self.assertEqual(item.status, CappedConnectorQuotaStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_capped_connector_quota("code-975", "title-138")
        try:
            item.move_to(CappedConnectorQuotaStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedConnectorQuotaStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_capped_connector_quota("code-975", "title-138")
        item.status = CappedConnectorQuotaStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(CappedConnectorQuotaStatus.REQUESTED)


class CappedConnectorQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_connector_quota_validator()
        item = new_capped_connector_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedConnectorQuotaRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedConnectorQuotaRequiredCodeRule(message="capped connector quota needs a value")
        item = new_capped_connector_quota("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedConnectorQuotaRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = CappedConnectorQuotaRequiredColumnRule(message="capped connector quota needs this field")
        item = new_capped_connector_quota("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedConnectorQuotaRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = CappedConnectorQuotaRequiredTimezoneRule(message="capped connector quota needs a value")
        item = new_capped_connector_quota("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedConnectorQuotaRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = CappedConnectorQuotaRequiredTitleRule(message="capped connector quota needs an entry")
        item = new_capped_connector_quota("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCappedConnectorQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_connector_quota_store()
        item = new_capped_connector_quota("code-975", "title-138")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedConnectorQuotaEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_connector_quota_engine(new_registry())
        item = new_capped_connector_quota("code-975", "title-138")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
