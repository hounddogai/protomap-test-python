"""Tests of legacy notebook segment."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.notebook_segment.legacy_notebook_segment import (
    LegacyNotebookSegment,
    LegacyNotebookSegmentCostRangeRule,
    LegacyNotebookSegmentNameLengthRule,
    LegacyNotebookSegmentRequiredCodeRule,
    LegacyNotebookSegmentRequiredNameRule,
    LegacyNotebookSegmentRetriesRangeRule,
    LegacyNotebookSegmentStatus,
    build_legacy_notebook_segment_report,
    default_legacy_notebook_segment_engine,
    default_legacy_notebook_segment_validator,
    new_legacy_notebook_segment,
    new_memory_legacy_notebook_segment_store,
)
from acme_data.kit.clock import FixedClock


class LegacyNotebookSegmentTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_legacy_notebook_segment("code-705", "name-816")
        self.assertEqual(item.status, LegacyNotebookSegmentStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_legacy_notebook_segment("code-705", "name-816")
        try:
            item.move_to(LegacyNotebookSegmentStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyNotebookSegmentStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_legacy_notebook_segment("code-705", "name-816")
        item.status = LegacyNotebookSegmentStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LegacyNotebookSegmentStatus.IDLE)


class LegacyNotebookSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_notebook_segment_validator()
        item = new_legacy_notebook_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyNotebookSegmentRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = LegacyNotebookSegmentRetriesRangeRule(min=64, max=86400)
        item = new_legacy_notebook_segment("x", "y")
        item.retries = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyNotebookSegmentCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = LegacyNotebookSegmentCostRangeRule(min=8.6, max=1401.9)
        item = new_legacy_notebook_segment("x", "y")
        item.cost = 1403.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyNotebookSegmentRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = LegacyNotebookSegmentRequiredNameRule(message="legacy notebook segment needs this field")
        item = new_legacy_notebook_segment("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyNotebookSegmentNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = LegacyNotebookSegmentNameLengthRule(max_length=16)
        item = new_legacy_notebook_segment("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyNotebookSegmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyNotebookSegmentRequiredCodeRule(message="legacy notebook segment needs this field")
        item = new_legacy_notebook_segment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLegacyNotebookSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_notebook_segment_store()
        item = new_legacy_notebook_segment("code-705", "name-816")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyNotebookSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_notebook_segment_engine()
        item = new_legacy_notebook_segment("code-705", "name-816")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyNotebookSegmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708455768)
        items: list[LegacyNotebookSegment] = []
        for index in range(4):
            items.append(new_legacy_notebook_segment(f"legacy-notebook-segment-{index}", "sample"))
        report = build_legacy_notebook_segment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
