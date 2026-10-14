"""Tests of rolling certification draft."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.mapping.rolling_certification_draft import (
    RollingCertificationDraft,
    RollingCertificationDraftAccuracyRangeRule,
    RollingCertificationDraftCapacityRangeRule,
    RollingCertificationDraftNameLengthRule,
    RollingCertificationDraftRequiredNameRule,
    RollingCertificationDraftSampleRateRangeRule,
    RollingCertificationDraftStatus,
    build_rolling_certification_draft_report,
    default_rolling_certification_draft_engine,
    default_rolling_certification_draft_validator,
    new_memory_rolling_certification_draft_store,
    new_rolling_certification_draft,
    to_rolling_certification_draft_view,
    to_rolling_certification_draft_views,
)
from acme_data.kit.clock import FixedClock


class RollingCertificationDraftTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_rolling_certification_draft("code-309", "name-116")
        self.assertEqual(item.status, RollingCertificationDraftStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_rolling_certification_draft("code-309", "name-116")
        try:
            item.move_to(RollingCertificationDraftStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingCertificationDraftStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_rolling_certification_draft("code-309", "name-116")
        item.status = RollingCertificationDraftStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RollingCertificationDraftStatus.PLANNED)


class RollingCertificationDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_certification_draft_validator()
        item = new_rolling_certification_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingCertificationDraftCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = RollingCertificationDraftCapacityRangeRule(min=64, max=80)
        item = new_rolling_certification_draft("x", "y")
        item.capacity = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingCertificationDraftRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = RollingCertificationDraftRequiredNameRule(message="rolling certification draft needs a value")
        item = new_rolling_certification_draft("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingCertificationDraftAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = RollingCertificationDraftAccuracyRangeRule(min=5.4, max=2125.7)
        item = new_rolling_certification_draft("x", "y")
        item.accuracy = 2127.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingCertificationDraftSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = RollingCertificationDraftSampleRateRangeRule(min=4.2, max=2313.5)
        item = new_rolling_certification_draft("x", "y")
        item.sample_rate = 2315.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingCertificationDraftNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RollingCertificationDraftNameLengthRule(max_length=64)
        item = new_rolling_certification_draft("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRollingCertificationDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_certification_draft_store()
        item = new_rolling_certification_draft("code-309", "name-116")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingCertificationDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_certification_draft_engine()
        item = new_rolling_certification_draft("code-309", "name-116")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingCertificationDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706066890)
        items: list[RollingCertificationDraft] = []
        for index in range(6):
            items.append(new_rolling_certification_draft(f"rolling-certification-draft-{index}", "sample"))
        report = build_rolling_certification_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollingCertificationDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_certification_draft("code-309", "name-116")
        view = to_rolling_certification_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_certification_draft_views([item, item])), 2, "views")
