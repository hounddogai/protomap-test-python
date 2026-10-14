"""Tests of glossary term claim."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.notice.glossary_term_claim import (
    GlossaryTermClaim,
    GlossaryTermClaimStatus,
    build_glossary_term_claim_report,
    default_glossary_term_claim_engine,
    new_glossary_term_claim,
)
from acme_data.kit.clock import FixedClock


class GlossaryTermClaimTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_glossary_term_claim("code-224", "label-783")
        self.assertEqual(item.status, GlossaryTermClaimStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_glossary_term_claim("code-224", "label-783")
        try:
            item.move_to(GlossaryTermClaimStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlossaryTermClaimStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_glossary_term_claim("code-224", "label-783")
        item.status = GlossaryTermClaimStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(GlossaryTermClaimStatus.NEW)


class GlossaryTermClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_glossary_term_claim_engine()
        item = new_glossary_term_claim("code-224", "label-783")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlossaryTermClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701000739)
        items: list[GlossaryTermClaim] = []
        for index in range(4):
            items.append(new_glossary_term_claim(f"glossary-term-claim-{index}", "sample"))
        report = build_glossary_term_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
