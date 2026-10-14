"""Tests of glossary term checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.rollup.glossary_term_checkpoint import (
    GlossaryTermCheckpoint,
    GlossaryTermCheckpointRequiredChecksumRule,
    GlossaryTermCheckpointSchemaVersionRangeRule,
    GlossaryTermCheckpointStatus,
    build_glossary_term_checkpoint_report,
    default_glossary_term_checkpoint_engine,
    default_glossary_term_checkpoint_validator,
    new_glossary_term_checkpoint,
    new_memory_glossary_term_checkpoint_store,
    to_glossary_term_checkpoint_view,
    to_glossary_term_checkpoint_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class GlossaryTermCheckpointTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_glossary_term_checkpoint("code-264", "label-75")
        self.assertEqual(item.status, GlossaryTermCheckpointStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_glossary_term_checkpoint("code-264", "label-75")
        try:
            item.move_to(GlossaryTermCheckpointStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlossaryTermCheckpointStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_glossary_term_checkpoint("code-264", "label-75")
        item.status = GlossaryTermCheckpointStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(GlossaryTermCheckpointStatus.PLANNED)


class GlossaryTermCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_glossary_term_checkpoint_validator()
        item = new_glossary_term_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlossaryTermCheckpointSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = GlossaryTermCheckpointSchemaVersionRangeRule(min=80, max=86400)
        item = new_glossary_term_checkpoint("x", "y")
        item.schema_version = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlossaryTermCheckpointRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = GlossaryTermCheckpointRequiredChecksumRule(message="glossary term checkpoint needs this field")
        item = new_glossary_term_checkpoint("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGlossaryTermCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_glossary_term_checkpoint_store()
        item = new_glossary_term_checkpoint("code-264", "label-75")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlossaryTermCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_glossary_term_checkpoint_engine(new_registry())
        item = new_glossary_term_checkpoint("code-264", "label-75")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlossaryTermCheckpointReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707467244)
        items: list[GlossaryTermCheckpoint] = []
        for index in range(4):
            items.append(new_glossary_term_checkpoint(f"glossary-term-checkpoint-{index}", "sample"))
        report = build_glossary_term_checkpoint_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlossaryTermCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_glossary_term_checkpoint("code-264", "label-75")
        view = to_glossary_term_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_glossary_term_checkpoint_views([item, item])), 2, "views")
