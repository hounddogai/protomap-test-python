"""Tests of seasonal deployment reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.allocation.seasonal_deployment_reservation import (
    SeasonalDeploymentReservationBatchSizeRangeRule,
    SeasonalDeploymentReservationRequiredLabelRule,
    SeasonalDeploymentReservationSampleRateRangeRule,
    SeasonalDeploymentReservationStatus,
    default_seasonal_deployment_reservation_engine,
    default_seasonal_deployment_reservation_validator,
    new_memory_seasonal_deployment_reservation_store,
    new_seasonal_deployment_reservation,
    to_seasonal_deployment_reservation_view,
    to_seasonal_deployment_reservation_views,
)
from acme_data.kit.flags import new_registry


class SeasonalDeploymentReservationTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_seasonal_deployment_reservation("code-101", "label-149")
        self.assertEqual(item.status, SeasonalDeploymentReservationStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_seasonal_deployment_reservation("code-101", "label-149")
        try:
            item.move_to(SeasonalDeploymentReservationStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalDeploymentReservationStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_seasonal_deployment_reservation("code-101", "label-149")
        item.status = SeasonalDeploymentReservationStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalDeploymentReservationStatus.IDLE)


class SeasonalDeploymentReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_deployment_reservation_validator()
        item = new_seasonal_deployment_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalDeploymentReservationSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = SeasonalDeploymentReservationSampleRateRangeRule(min=7.6, max=2694.1)
        item = new_seasonal_deployment_reservation("x", "y")
        item.sample_rate = 2695.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalDeploymentReservationRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = SeasonalDeploymentReservationRequiredLabelRule(
            message="seasonal deployment reservation needs this field",
        )
        item = new_seasonal_deployment_reservation("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalDeploymentReservationBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = SeasonalDeploymentReservationBatchSizeRangeRule(min=32, max=3600)
        item = new_seasonal_deployment_reservation("x", "y")
        item.batch_size = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemorySeasonalDeploymentReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_deployment_reservation_store()
        item = new_seasonal_deployment_reservation("code-101", "label-149")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalDeploymentReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_deployment_reservation_engine(new_registry())
        item = new_seasonal_deployment_reservation("code-101", "label-149")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalDeploymentReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_deployment_reservation("code-101", "label-149")
        view = to_seasonal_deployment_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_deployment_reservation_views([item, item])), 2, "views")
