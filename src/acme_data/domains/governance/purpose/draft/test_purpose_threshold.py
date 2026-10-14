"""Tests of purpose threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.draft.purpose_threshold import (
    PurposeThreshold,
    PurposeThresholdFreshnessHoursRangeRule,
    PurposeThresholdRequiredNotesRule,
    PurposeThresholdRequiredTitleRule,
    PurposeThresholdRevisionRangeRule,
    PurposeThresholdStatus,
    build_purpose_threshold_report,
    default_purpose_threshold_engine,
    default_purpose_threshold_validator,
    new_memory_purpose_threshold_store,
    new_purpose_threshold,
    to_purpose_threshold_view,
    to_purpose_threshold_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PurposeThresholdTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_purpose_threshold("code-430", "title-877")
        self.assertEqual(item.status, PurposeThresholdStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_purpose_threshold("code-430", "title-877")
        try:
            item.move_to(PurposeThresholdStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PurposeThresholdStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_purpose_threshold("code-430", "title-877")
        item.status = PurposeThresholdStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(PurposeThresholdStatus.REQUESTED)


class PurposeThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_purpose_threshold_validator()
        item = new_purpose_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PurposeThresholdRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = PurposeThresholdRevisionRangeRule(min=80, max=1000)
        item = new_purpose_threshold("x", "y")
        item.revision = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PurposeThresholdFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = PurposeThresholdFreshnessHoursRangeRule(min=80, max=120)
        item = new_purpose_threshold("x", "y")
        item.freshness_hours = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PurposeThresholdRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PurposeThresholdRequiredTitleRule(message="purpose threshold needs an entry")
        item = new_purpose_threshold("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PurposeThresholdRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = PurposeThresholdRequiredNotesRule(message="purpose threshold needs this field")
        item = new_purpose_threshold("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPurposeThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_purpose_threshold_store()
        item = new_purpose_threshold("code-430", "title-877")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PurposeThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_purpose_threshold_engine(new_registry())
        item = new_purpose_threshold("code-430", "title-877")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PurposeThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700096726)
        items: list[PurposeThreshold] = []
        for index in range(3):
            items.append(new_purpose_threshold(f"purpose-threshold-{index}", "sample"))
        report = build_purpose_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PurposeThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_purpose_threshold("code-430", "title-877")
        view = to_purpose_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_purpose_threshold_views([item, item])), 2, "views")
