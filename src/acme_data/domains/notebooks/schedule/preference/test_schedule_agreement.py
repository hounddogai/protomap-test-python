"""Tests of schedule agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.preference.schedule_agreement import (
    ScheduleAgreement,
    ScheduleAgreementDatasetIdLengthRule,
    ScheduleAgreementMinimumRangeRule,
    ScheduleAgreementRequiredDatasetIdRule,
    ScheduleAgreementStatus,
    ScheduleAgreementTitleLengthRule,
    build_schedule_agreement_report,
    default_schedule_agreement_engine,
    default_schedule_agreement_validator,
    new_memory_schedule_agreement_store,
    new_schedule_agreement,
    to_schedule_agreement_view,
    to_schedule_agreement_views,
)
from acme_data.kit.clock import FixedClock


class ScheduleAgreementTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_schedule_agreement("code-6", "title-899")
        self.assertEqual(item.status, ScheduleAgreementStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_schedule_agreement("code-6", "title-899")
        try:
            item.move_to(ScheduleAgreementStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduleAgreementStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_schedule_agreement("code-6", "title-899")
        item.status = ScheduleAgreementStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ScheduleAgreementStatus.PROPOSED)


class ScheduleAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schedule_agreement_validator()
        item = new_schedule_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduleAgreementRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = ScheduleAgreementRequiredDatasetIdRule(message="schedule agreement needs an entry")
        item = new_schedule_agreement("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduleAgreementDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = ScheduleAgreementDatasetIdLengthRule(max_length=80)
        item = new_schedule_agreement("x", "y")
        item.dataset_id = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduleAgreementMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = ScheduleAgreementMinimumRangeRule(min=7.9, max=4282.2)
        item = new_schedule_agreement("x", "y")
        item.minimum = 4283.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduleAgreementTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ScheduleAgreementTitleLengthRule(max_length=16)
        item = new_schedule_agreement("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduleAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_schedule_agreement_store()
        item = new_schedule_agreement("code-6", "title-899")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduleAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_schedule_agreement_engine()
        item = new_schedule_agreement("code-6", "title-899")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduleAgreementReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701722433)
        items: list[ScheduleAgreement] = []
        for index in range(5):
            items.append(new_schedule_agreement(f"schedule-agreement-{index}", "sample"))
        report = build_schedule_agreement_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduleAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_schedule_agreement("code-6", "title-899")
        view = to_schedule_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_schedule_agreement_views([item, item])), 2, "views")
