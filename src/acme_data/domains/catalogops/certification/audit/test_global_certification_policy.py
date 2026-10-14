"""Tests of global certification policy."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.audit.global_certification_policy import (
    GlobalCertificationPolicyStatus,
    default_global_certification_policy_engine,
    new_global_certification_policy,
)
from acme_data.kit.flags import new_registry


class GlobalCertificationPolicyTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_global_certification_policy("code-449", "title-533")
        self.assertEqual(item.status, GlobalCertificationPolicyStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_global_certification_policy("code-449", "title-533")
        try:
            item.move_to(GlobalCertificationPolicyStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalCertificationPolicyStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_global_certification_policy("code-449", "title-533")
        item.status = GlobalCertificationPolicyStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(GlobalCertificationPolicyStatus.PLANNED)


class GlobalCertificationPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_certification_policy_engine(new_registry())
        item = new_global_certification_policy("code-449", "title-533")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
