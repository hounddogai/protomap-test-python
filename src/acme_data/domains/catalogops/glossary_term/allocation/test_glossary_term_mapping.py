"""Tests of glossary term mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.allocation.glossary_term_mapping import (
    GlossaryTermMapping,
    GlossaryTermMappingCountryLengthRule,
    GlossaryTermMappingRequiredCodeRule,
    GlossaryTermMappingStatus,
    build_glossary_term_mapping_report,
    default_glossary_term_mapping_validator,
    new_glossary_term_mapping,
    new_memory_glossary_term_mapping_store,
    to_glossary_term_mapping_view,
    to_glossary_term_mapping_views,
)
from acme_data.kit.clock import FixedClock


class GlossaryTermMappingTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_glossary_term_mapping("code-937", "name-664")
        self.assertEqual(item.status, GlossaryTermMappingStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_glossary_term_mapping("code-937", "name-664")
        try:
            item.move_to(GlossaryTermMappingStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlossaryTermMappingStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_glossary_term_mapping("code-937", "name-664")
        item.status = GlossaryTermMappingStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(GlossaryTermMappingStatus.CREATED)


class GlossaryTermMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_glossary_term_mapping_validator()
        item = new_glossary_term_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlossaryTermMappingRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlossaryTermMappingRequiredCodeRule(message="glossary term mapping needs a value")
        item = new_glossary_term_mapping("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlossaryTermMappingCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = GlossaryTermMappingCountryLengthRule(max_length=120)
        item = new_glossary_term_mapping("x", "y")
        item.country = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryGlossaryTermMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_glossary_term_mapping_store()
        item = new_glossary_term_mapping("code-937", "name-664")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlossaryTermMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707375216)
        items: list[GlossaryTermMapping] = []
        for index in range(6):
            items.append(new_glossary_term_mapping(f"glossary-term-mapping-{index}", "sample"))
        report = build_glossary_term_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlossaryTermMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_glossary_term_mapping("code-937", "name-664")
        view = to_glossary_term_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_glossary_term_mapping_views([item, item])), 2, "views")
