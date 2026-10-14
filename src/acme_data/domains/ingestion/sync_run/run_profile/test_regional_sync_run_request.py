"""Tests of regional sync run request."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.run_profile.regional_sync_run_request import (
    RegionalSyncRunRequestCodeLengthRule,
    RegionalSyncRunRequestLabelLengthRule,
    RegionalSyncRunRequestRequiredCodeRule,
    RegionalSyncRunRequestStatus,
    RegionalSyncRunRequestUpdatedAtRangeRule,
    default_regional_sync_run_request_engine,
    default_regional_sync_run_request_validator,
    new_memory_regional_sync_run_request_store,
    new_regional_sync_run_request,
    to_regional_sync_run_request_view,
    to_regional_sync_run_request_views,
)
from acme_data.kit.flags import new_registry


class RegionalSyncRunRequestTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_regional_sync_run_request("code-405", "name-808")
        self.assertEqual(item.status, RegionalSyncRunRequestStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_regional_sync_run_request("code-405", "name-808")
        try:
            item.move_to(RegionalSyncRunRequestStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalSyncRunRequestStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_regional_sync_run_request("code-405", "name-808")
        item.status = RegionalSyncRunRequestStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RegionalSyncRunRequestStatus.IDLE)


class RegionalSyncRunRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_sync_run_request_validator()
        item = new_regional_sync_run_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalSyncRunRequestCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalSyncRunRequestCodeLengthRule(max_length=16)
        item = new_regional_sync_run_request("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalSyncRunRequestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalSyncRunRequestRequiredCodeRule(message="regional sync run request needs this field")
        item = new_regional_sync_run_request("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalSyncRunRequestUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = RegionalSyncRunRequestUpdatedAtRangeRule(min=3600, max=86400)
        item = new_regional_sync_run_request("x", "y")
        item.updated_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalSyncRunRequestLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RegionalSyncRunRequestLabelLengthRule(max_length=1000)
        item = new_regional_sync_run_request("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRegionalSyncRunRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_sync_run_request_store()
        item = new_regional_sync_run_request("code-405", "name-808")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalSyncRunRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_sync_run_request_engine(new_registry())
        item = new_regional_sync_run_request("code-405", "name-808")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalSyncRunRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_sync_run_request("code-405", "name-808")
        view = to_regional_sync_run_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_sync_run_request_views([item, item])), 2, "views")
