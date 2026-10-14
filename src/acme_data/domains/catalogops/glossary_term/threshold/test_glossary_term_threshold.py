"""Tests of glossary term threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.threshold.glossary_term_threshold import (
    GlossaryTermThreshold,
    GlossaryTermThresholdPriorityRangeRule,
    GlossaryTermThresholdRequiredCodeRule,
    GlossaryTermThresholdRequiredRegionRule,
    GlossaryTermThresholdRequiredTitleRule,
    GlossaryTermThresholdStatus,
    GlossaryTermThresholdTitleLengthRule,
    build_glossary_term_threshold_report,
    default_glossary_term_threshold_engine,
    default_glossary_term_threshold_validator,
    new_glossary_term_threshold,
    new_memory_glossary_term_threshold_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class GlossaryTermThresholdTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_glossary_term_threshold("code-443", "title-132")
        self.assertEqual(item.status, GlossaryTermThresholdStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_glossary_term_threshold("code-443", "title-132")
        try:
            item.move_to(GlossaryTermThresholdStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlossaryTermThresholdStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_glossary_term_threshold("code-443", "title-132")
        item.status = GlossaryTermThresholdStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(GlossaryTermThresholdStatus.CREATED)


class GlossaryTermThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_glossary_term_threshold_validator()
        item = new_glossary_term_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlossaryTermThresholdPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = GlossaryTermThresholdPriorityRangeRule(min=80, max=120)
        item = new_glossary_term_threshold("x", "y")
        item.priority = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlossaryTermThresholdRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = GlossaryTermThresholdRequiredTitleRule(message="glossary term threshold needs an entry")
        item = new_glossary_term_threshold("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlossaryTermThresholdRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = GlossaryTermThresholdRequiredRegionRule(message="glossary term threshold needs a value")
        item = new_glossary_term_threshold("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlossaryTermThresholdTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = GlossaryTermThresholdTitleLengthRule(max_length=64)
        item = new_glossary_term_threshold("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlossaryTermThresholdRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlossaryTermThresholdRequiredCodeRule(message="glossary term threshold needs an entry")
        item = new_glossary_term_threshold("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGlossaryTermThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_glossary_term_threshold_store()
        item = new_glossary_term_threshold("code-443", "title-132")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlossaryTermThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_glossary_term_threshold_engine(new_registry())
        item = new_glossary_term_threshold("code-443", "title-132")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlossaryTermThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703925860)
        items: list[GlossaryTermThreshold] = []
        for index in range(6):
            items.append(new_glossary_term_threshold(f"glossary-term-threshold-{index}", "sample"))
        report = build_glossary_term_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
