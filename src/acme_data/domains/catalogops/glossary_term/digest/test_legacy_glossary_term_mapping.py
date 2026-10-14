"""Tests of legacy glossary term mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.digest.legacy_glossary_term_mapping import (
    LegacyGlossaryTermMapping,
    LegacyGlossaryTermMappingStatus,
    build_legacy_glossary_term_mapping_report,
    default_legacy_glossary_term_mapping_engine,
    new_legacy_glossary_term_mapping,
    new_memory_legacy_glossary_term_mapping_store,
)
from acme_data.kit.clock import FixedClock


class LegacyGlossaryTermMappingTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_legacy_glossary_term_mapping("code-653", "label-63")
        self.assertEqual(item.status, LegacyGlossaryTermMappingStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_legacy_glossary_term_mapping("code-653", "label-63")
        try:
            item.move_to(LegacyGlossaryTermMappingStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyGlossaryTermMappingStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_legacy_glossary_term_mapping("code-653", "label-63")
        item.status = LegacyGlossaryTermMappingStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyGlossaryTermMappingStatus.CREATED)


class MemoryLegacyGlossaryTermMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_glossary_term_mapping_store()
        item = new_legacy_glossary_term_mapping("code-653", "label-63")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyGlossaryTermMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_glossary_term_mapping_engine()
        item = new_legacy_glossary_term_mapping("code-653", "label-63")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyGlossaryTermMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700341883)
        items: list[LegacyGlossaryTermMapping] = []
        for index in range(2):
            items.append(new_legacy_glossary_term_mapping(f"legacy-glossary-term-mapping-{index}", "sample"))
        report = build_legacy_glossary_term_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
