"""Tests of primary domain plan."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.domain_baseline.primary_domain_plan import (
    PrimaryDomainPlanStatus,
    default_primary_domain_plan_engine,
    new_primary_domain_plan,
    to_primary_domain_plan_view,
    to_primary_domain_plan_views,
)
from acme_data.kit.flags import new_registry


class PrimaryDomainPlanTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_primary_domain_plan("code-36", "title-123")
        self.assertEqual(item.status, PrimaryDomainPlanStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_primary_domain_plan("code-36", "title-123")
        try:
            item.move_to(PrimaryDomainPlanStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryDomainPlanStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_primary_domain_plan("code-36", "title-123")
        item.status = PrimaryDomainPlanStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PrimaryDomainPlanStatus.PROPOSED)


class PrimaryDomainPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_domain_plan_engine(new_registry())
        item = new_primary_domain_plan("code-36", "title-123")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryDomainPlanViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_domain_plan("code-36", "title-123")
        view = to_primary_domain_plan_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_domain_plan_views([item, item])), 2, "views")
