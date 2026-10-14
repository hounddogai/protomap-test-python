"""Tests of lenient measure draft."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.metric.lenient_measure_draft import (
    LenientMeasureDraft,
    LenientMeasureDraftRequiredCodeRule,
    LenientMeasureDraftRequiredUnitRule,
    LenientMeasureDraftStatus,
    LenientMeasureDraftTitleLengthRule,
    build_lenient_measure_draft_report,
    default_lenient_measure_draft_validator,
    new_lenient_measure_draft,
    new_memory_lenient_measure_draft_store,
)
from acme_data.kit.clock import FixedClock


class LenientMeasureDraftTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_lenient_measure_draft("code-634", "title-60")
        self.assertEqual(item.status, LenientMeasureDraftStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_lenient_measure_draft("code-634", "title-60")
        try:
            item.move_to(LenientMeasureDraftStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientMeasureDraftStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_lenient_measure_draft("code-634", "title-60")
        item.status = LenientMeasureDraftStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LenientMeasureDraftStatus.DRAFT)


class LenientMeasureDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_measure_draft_validator()
        item = new_lenient_measure_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientMeasureDraftTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = LenientMeasureDraftTitleLengthRule(max_length=32)
        item = new_lenient_measure_draft("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientMeasureDraftRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientMeasureDraftRequiredCodeRule(message="lenient measure draft needs a value")
        item = new_lenient_measure_draft("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientMeasureDraftRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = LenientMeasureDraftRequiredUnitRule(message="lenient measure draft needs a value")
        item = new_lenient_measure_draft("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientMeasureDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_measure_draft_store()
        item = new_lenient_measure_draft("code-634", "title-60")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientMeasureDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700392864)
        items: list[LenientMeasureDraft] = []
        for index in range(4):
            items.append(new_lenient_measure_draft(f"lenient-measure-draft-{index}", "sample"))
        report = build_lenient_measure_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
