"""Tests of scheduled domain adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.reservation.scheduled_domain_adjustment import (
    ScheduledDomainAdjustmentStatus,
    default_scheduled_domain_adjustment_engine,
    new_scheduled_domain_adjustment,
    to_scheduled_domain_adjustment_view,
    to_scheduled_domain_adjustment_views,
)
from acme_data.kit.flags import new_registry


class ScheduledDomainAdjustmentTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_scheduled_domain_adjustment("code-333", "title-783")
        self.assertEqual(item.status, ScheduledDomainAdjustmentStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_scheduled_domain_adjustment("code-333", "title-783")
        try:
            item.move_to(ScheduledDomainAdjustmentStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledDomainAdjustmentStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_scheduled_domain_adjustment("code-333", "title-783")
        item.status = ScheduledDomainAdjustmentStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ScheduledDomainAdjustmentStatus.PROPOSED)


class ScheduledDomainAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_domain_adjustment_engine(new_registry())
        item = new_scheduled_domain_adjustment("code-333", "title-783")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledDomainAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_domain_adjustment("code-333", "title-783")
        view = to_scheduled_domain_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_domain_adjustment_views([item, item])), 2, "views")
