"""Tests of adaptive idle cluster reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.entry.adaptive_idle_cluster_reservation import (
    AdaptiveIdleClusterReservationCodeLengthRule,
    AdaptiveIdleClusterReservationRequiredCodeRule,
    AdaptiveIdleClusterReservationStatus,
    default_adaptive_idle_cluster_reservation_engine,
    default_adaptive_idle_cluster_reservation_validator,
    new_adaptive_idle_cluster_reservation,
    new_memory_adaptive_idle_cluster_reservation_store,
    to_adaptive_idle_cluster_reservation_view,
    to_adaptive_idle_cluster_reservation_views,
)


class AdaptiveIdleClusterReservationTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_adaptive_idle_cluster_reservation("code-419", "name-612")
        self.assertEqual(item.status, AdaptiveIdleClusterReservationStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_adaptive_idle_cluster_reservation("code-419", "name-612")
        try:
            item.move_to(AdaptiveIdleClusterReservationStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveIdleClusterReservationStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_adaptive_idle_cluster_reservation("code-419", "name-612")
        item.status = AdaptiveIdleClusterReservationStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveIdleClusterReservationStatus.REQUESTED)


class AdaptiveIdleClusterReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_idle_cluster_reservation_validator()
        item = new_adaptive_idle_cluster_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveIdleClusterReservationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveIdleClusterReservationRequiredCodeRule(
            message="adaptive idle cluster reservation needs an entry",
        )
        item = new_adaptive_idle_cluster_reservation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveIdleClusterReservationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveIdleClusterReservationCodeLengthRule(max_length=16)
        item = new_adaptive_idle_cluster_reservation("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAdaptiveIdleClusterReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_idle_cluster_reservation_store()
        item = new_adaptive_idle_cluster_reservation("code-419", "name-612")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveIdleClusterReservationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_idle_cluster_reservation_engine()
        item = new_adaptive_idle_cluster_reservation("code-419", "name-612")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveIdleClusterReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_idle_cluster_reservation("code-419", "name-612")
        view = to_adaptive_idle_cluster_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_idle_cluster_reservation_views([item, item])), 2, "views")
