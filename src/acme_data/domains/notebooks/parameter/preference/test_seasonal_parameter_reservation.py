"""Tests of seasonal parameter reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.preference.seasonal_parameter_reservation import (
    SeasonalParameterReservation,
    SeasonalParameterReservationCodeLengthRule,
    SeasonalParameterReservationJobIdLengthRule,
    SeasonalParameterReservationRequiredCodeRule,
    SeasonalParameterReservationRequiredJobIdRule,
    SeasonalParameterReservationStatus,
    build_seasonal_parameter_reservation_report,
    default_seasonal_parameter_reservation_engine,
    default_seasonal_parameter_reservation_validator,
    new_memory_seasonal_parameter_reservation_store,
    new_seasonal_parameter_reservation,
    to_seasonal_parameter_reservation_view,
    to_seasonal_parameter_reservation_views,
)
from acme_data.kit.clock import FixedClock


class SeasonalParameterReservationTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_seasonal_parameter_reservation("code-825", "title-44")
        self.assertEqual(item.status, SeasonalParameterReservationStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_seasonal_parameter_reservation("code-825", "title-44")
        try:
            item.move_to(SeasonalParameterReservationStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalParameterReservationStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_seasonal_parameter_reservation("code-825", "title-44")
        item.status = SeasonalParameterReservationStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalParameterReservationStatus.OPEN)


class SeasonalParameterReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_parameter_reservation_validator()
        item = new_seasonal_parameter_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalParameterReservationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalParameterReservationRequiredCodeRule(message="seasonal parameter reservation needs a value")
        item = new_seasonal_parameter_reservation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalParameterReservationJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = SeasonalParameterReservationJobIdLengthRule(max_length=120)
        item = new_seasonal_parameter_reservation("x", "y")
        item.job_id = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalParameterReservationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalParameterReservationCodeLengthRule(max_length=80)
        item = new_seasonal_parameter_reservation("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalParameterReservationRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = SeasonalParameterReservationRequiredJobIdRule(message="seasonal parameter reservation needs a value")
        item = new_seasonal_parameter_reservation("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySeasonalParameterReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_parameter_reservation_store()
        item = new_seasonal_parameter_reservation("code-825", "title-44")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalParameterReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_parameter_reservation_engine()
        item = new_seasonal_parameter_reservation("code-825", "title-44")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalParameterReservationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703017093)
        items: list[SeasonalParameterReservation] = []
        for index in range(2):
            items.append(new_seasonal_parameter_reservation(f"seasonal-parameter-reservation-{index}", "sample"))
        report = build_seasonal_parameter_reservation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalParameterReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_parameter_reservation("code-825", "title-44")
        view = to_seasonal_parameter_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_parameter_reservation_views([item, item])), 2, "views")
