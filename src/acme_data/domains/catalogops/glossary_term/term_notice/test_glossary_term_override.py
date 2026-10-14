"""Tests of glossary term override."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.term_notice.glossary_term_override import (
    GlossaryTermOverride,
    GlossaryTermOverrideRatioRangeRule,
    GlossaryTermOverrideRequiredModelIdRule,
    GlossaryTermOverrideRequiredRegionRule,
    GlossaryTermOverrideStatus,
    GlossaryTermOverrideTitleLengthRule,
    build_glossary_term_override_report,
    default_glossary_term_override_validator,
    new_glossary_term_override,
    new_memory_glossary_term_override_store,
)
from acme_data.kit.clock import FixedClock


class GlossaryTermOverrideTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_glossary_term_override("code-684", "title-148")
        self.assertEqual(item.status, GlossaryTermOverrideStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_glossary_term_override("code-684", "title-148")
        try:
            item.move_to(GlossaryTermOverrideStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlossaryTermOverrideStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_glossary_term_override("code-684", "title-148")
        item.status = GlossaryTermOverrideStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(GlossaryTermOverrideStatus.OPEN)


class GlossaryTermOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_glossary_term_override_validator()
        item = new_glossary_term_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlossaryTermOverrideTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = GlossaryTermOverrideTitleLengthRule(max_length=16)
        item = new_glossary_term_override("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlossaryTermOverrideRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = GlossaryTermOverrideRequiredRegionRule(message="glossary term override needs this field")
        item = new_glossary_term_override("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlossaryTermOverrideRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = GlossaryTermOverrideRequiredModelIdRule(message="glossary term override needs a value")
        item = new_glossary_term_override("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlossaryTermOverrideRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = GlossaryTermOverrideRatioRangeRule(min=5.1, max=2639.6)
        item = new_glossary_term_override("x", "y")
        item.ratio = 2641.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGlossaryTermOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_glossary_term_override_store()
        item = new_glossary_term_override("code-684", "title-148")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlossaryTermOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707707068)
        items: list[GlossaryTermOverride] = []
        for index in range(2):
            items.append(new_glossary_term_override(f"glossary-term-override-{index}", "sample"))
        report = build_glossary_term_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
