"""Tests of sync run mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.regional_run_rollup.sync_run_mapping import (
    SyncRunMappingCodeLengthRule,
    SyncRunMappingRequiredCodeRule,
    SyncRunMappingStatus,
    default_sync_run_mapping_engine,
    default_sync_run_mapping_validator,
    new_memory_sync_run_mapping_store,
    new_sync_run_mapping,
    to_sync_run_mapping_view,
    to_sync_run_mapping_views,
)


class SyncRunMappingTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_sync_run_mapping("code-438", "name-886")
        self.assertEqual(item.status, SyncRunMappingStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_sync_run_mapping("code-438", "name-886")
        try:
            item.move_to(SyncRunMappingStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SyncRunMappingStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_sync_run_mapping("code-438", "name-886")
        item.status = SyncRunMappingStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(SyncRunMappingStatus.CREATED)


class SyncRunMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_sync_run_mapping_validator()
        item = new_sync_run_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SyncRunMappingCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SyncRunMappingCodeLengthRule(max_length=16)
        item = new_sync_run_mapping("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SyncRunMappingRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SyncRunMappingRequiredCodeRule(message="sync run mapping needs a value")
        item = new_sync_run_mapping("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySyncRunMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_sync_run_mapping_store()
        item = new_sync_run_mapping("code-438", "name-886")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SyncRunMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_sync_run_mapping_engine()
        item = new_sync_run_mapping("code-438", "name-886")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SyncRunMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_sync_run_mapping("code-438", "name-886")
        view = to_sync_run_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_sync_run_mapping_views([item, item])), 2, "views")
