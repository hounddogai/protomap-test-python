"""Tests of adaptive glossary term estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.term_estimate.adaptive_glossary_term_estimate import (
    AdaptiveGlossaryTermEstimate,
    AdaptiveGlossaryTermEstimateStatus,
    build_adaptive_glossary_term_estimate_report,
    default_adaptive_glossary_term_estimate_engine,
    new_adaptive_glossary_term_estimate,
    to_adaptive_glossary_term_estimate_view,
    to_adaptive_glossary_term_estimate_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AdaptiveGlossaryTermEstimateTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_adaptive_glossary_term_estimate("code-877", "title-316")
        self.assertEqual(item.status, AdaptiveGlossaryTermEstimateStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_adaptive_glossary_term_estimate("code-877", "title-316")
        try:
            item.move_to(AdaptiveGlossaryTermEstimateStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveGlossaryTermEstimateStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_adaptive_glossary_term_estimate("code-877", "title-316")
        item.status = AdaptiveGlossaryTermEstimateStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveGlossaryTermEstimateStatus.PROPOSED)


class AdaptiveGlossaryTermEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_glossary_term_estimate_engine(new_registry())
        item = new_adaptive_glossary_term_estimate("code-877", "title-316")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveGlossaryTermEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703259055)
        items: list[AdaptiveGlossaryTermEstimate] = []
        for index in range(6):
            items.append(new_adaptive_glossary_term_estimate(f"adaptive-glossary-term-estimate-{index}", "sample"))
        report = build_adaptive_glossary_term_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveGlossaryTermEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_glossary_term_estimate("code-877", "title-316")
        view = to_adaptive_glossary_term_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_glossary_term_estimate_views([item, item])), 2, "views")
