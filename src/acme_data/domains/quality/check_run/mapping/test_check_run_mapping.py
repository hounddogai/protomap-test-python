"""Tests of check run mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.mapping.check_run_mapping import (
    CheckRunMappingStatus,
    default_check_run_mapping_engine,
    new_check_run_mapping,
    new_memory_check_run_mapping_store,
)


class CheckRunMappingTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_check_run_mapping("code-195", "title-974")
        self.assertEqual(item.status, CheckRunMappingStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_check_run_mapping("code-195", "title-974")
        try:
            item.move_to(CheckRunMappingStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CheckRunMappingStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_check_run_mapping("code-195", "title-974")
        item.status = CheckRunMappingStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(CheckRunMappingStatus.CREATED)


class MemoryCheckRunMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_check_run_mapping_store()
        item = new_check_run_mapping("code-195", "title-974")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CheckRunMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_check_run_mapping_engine()
        item = new_check_run_mapping("code-195", "title-974")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
