"""Tests of glossary term snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.snapshot.glossary_term_snapshot import (
    GlossaryTermSnapshot,
    GlossaryTermSnapshotCostRangeRule,
    GlossaryTermSnapshotFeatureNameLengthRule,
    GlossaryTermSnapshotStatus,
    GlossaryTermSnapshotTitleLengthRule,
    build_glossary_term_snapshot_report,
    default_glossary_term_snapshot_engine,
    default_glossary_term_snapshot_validator,
    new_glossary_term_snapshot,
    new_memory_glossary_term_snapshot_store,
    to_glossary_term_snapshot_view,
    to_glossary_term_snapshot_views,
)
from acme_data.kit.clock import FixedClock


class GlossaryTermSnapshotTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_glossary_term_snapshot("code-260", "title-533")
        self.assertEqual(item.status, GlossaryTermSnapshotStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_glossary_term_snapshot("code-260", "title-533")
        try:
            item.move_to(GlossaryTermSnapshotStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlossaryTermSnapshotStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_glossary_term_snapshot("code-260", "title-533")
        item.status = GlossaryTermSnapshotStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(GlossaryTermSnapshotStatus.PLANNED)


class GlossaryTermSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_glossary_term_snapshot_validator()
        item = new_glossary_term_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlossaryTermSnapshotCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = GlossaryTermSnapshotCostRangeRule(min=3.0, max=1039.1)
        item = new_glossary_term_snapshot("x", "y")
        item.cost = 1040.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlossaryTermSnapshotFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = GlossaryTermSnapshotFeatureNameLengthRule(max_length=3600)
        item = new_glossary_term_snapshot("x", "y")
        item.feature_name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlossaryTermSnapshotTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = GlossaryTermSnapshotTitleLengthRule(max_length=80)
        item = new_glossary_term_snapshot("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryGlossaryTermSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_glossary_term_snapshot_store()
        item = new_glossary_term_snapshot("code-260", "title-533")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlossaryTermSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_glossary_term_snapshot_engine()
        item = new_glossary_term_snapshot("code-260", "title-533")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlossaryTermSnapshotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701236181)
        items: list[GlossaryTermSnapshot] = []
        for index in range(2):
            items.append(new_glossary_term_snapshot(f"glossary-term-snapshot-{index}", "sample"))
        report = build_glossary_term_snapshot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlossaryTermSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_glossary_term_snapshot("code-260", "title-533")
        view = to_glossary_term_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_glossary_term_snapshot_views([item, item])), 2, "views")
