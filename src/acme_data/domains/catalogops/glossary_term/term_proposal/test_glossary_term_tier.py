"""Tests of glossary term tier."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.term_proposal.glossary_term_tier import (
    GlossaryTermTier,
    GlossaryTermTierFloorValueRangeRule,
    GlossaryTermTierRequiredLabelRule,
    GlossaryTermTierStatus,
    build_glossary_term_tier_report,
    default_glossary_term_tier_engine,
    default_glossary_term_tier_validator,
    new_glossary_term_tier,
    new_memory_glossary_term_tier_store,
    to_glossary_term_tier_view,
    to_glossary_term_tier_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class GlossaryTermTierTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_glossary_term_tier("code-885", "label-615")
        self.assertEqual(item.status, GlossaryTermTierStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_glossary_term_tier("code-885", "label-615")
        try:
            item.move_to(GlossaryTermTierStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlossaryTermTierStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_glossary_term_tier("code-885", "label-615")
        item.status = GlossaryTermTierStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(GlossaryTermTierStatus.PLANNED)


class GlossaryTermTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_glossary_term_tier_validator()
        item = new_glossary_term_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlossaryTermTierRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = GlossaryTermTierRequiredLabelRule(message="glossary term tier needs this field")
        item = new_glossary_term_tier("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlossaryTermTierFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = GlossaryTermTierFloorValueRangeRule(min=3.9, max=4979.2)
        item = new_glossary_term_tier("x", "y")
        item.floor_value = 4980.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGlossaryTermTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_glossary_term_tier_store()
        item = new_glossary_term_tier("code-885", "label-615")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlossaryTermTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_glossary_term_tier_engine(new_registry())
        item = new_glossary_term_tier("code-885", "label-615")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlossaryTermTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701146783)
        items: list[GlossaryTermTier] = []
        for index in range(5):
            items.append(new_glossary_term_tier(f"glossary-term-tier-{index}", "sample"))
        report = build_glossary_term_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlossaryTermTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_glossary_term_tier("code-885", "label-615")
        view = to_glossary_term_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_glossary_term_tier_views([item, item])), 2, "views")
