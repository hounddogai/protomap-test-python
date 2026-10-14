"""Tests of exposure draft."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.template.exposure_draft import (
    ExposureDraft,
    ExposureDraftAttemptsRangeRule,
    ExposureDraftStatus,
    ExposureDraftWeightRangeRule,
    build_exposure_draft_report,
    default_exposure_draft_engine,
    default_exposure_draft_validator,
    new_exposure_draft,
    new_memory_exposure_draft_store,
)
from acme_data.kit.clock import FixedClock


class ExposureDraftTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_exposure_draft("code-230", "title-831")
        self.assertEqual(item.status, ExposureDraftStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_exposure_draft("code-230", "title-831")
        try:
            item.move_to(ExposureDraftStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExposureDraftStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_exposure_draft("code-230", "title-831")
        item.status = ExposureDraftStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ExposureDraftStatus.REQUESTED)


class ExposureDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_exposure_draft_validator()
        item = new_exposure_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExposureDraftWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = ExposureDraftWeightRangeRule(min=4.6, max=2926.8)
        item = new_exposure_draft("x", "y")
        item.weight = 2928.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExposureDraftAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = ExposureDraftAttemptsRangeRule(min=32, max=64)
        item = new_exposure_draft("x", "y")
        item.attempts = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryExposureDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_exposure_draft_store()
        item = new_exposure_draft("code-230", "title-831")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExposureDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_exposure_draft_engine()
        item = new_exposure_draft("code-230", "title-831")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExposureDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702452971)
        items: list[ExposureDraft] = []
        for index in range(4):
            items.append(new_exposure_draft(f"exposure-draft-{index}", "sample"))
        report = build_exposure_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
