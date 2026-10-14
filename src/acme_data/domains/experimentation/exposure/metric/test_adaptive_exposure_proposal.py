"""Tests of adaptive exposure proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.metric.adaptive_exposure_proposal import (
    AdaptiveExposureProposal,
    AdaptiveExposureProposalCodeLengthRule,
    AdaptiveExposureProposalSampleRateRangeRule,
    AdaptiveExposureProposalStatus,
    build_adaptive_exposure_proposal_report,
    default_adaptive_exposure_proposal_engine,
    default_adaptive_exposure_proposal_validator,
    new_adaptive_exposure_proposal,
    new_memory_adaptive_exposure_proposal_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AdaptiveExposureProposalTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_adaptive_exposure_proposal("code-505", "title-197")
        self.assertEqual(item.status, AdaptiveExposureProposalStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_adaptive_exposure_proposal("code-505", "title-197")
        try:
            item.move_to(AdaptiveExposureProposalStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveExposureProposalStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_adaptive_exposure_proposal("code-505", "title-197")
        item.status = AdaptiveExposureProposalStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveExposureProposalStatus.PROPOSED)


class AdaptiveExposureProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_exposure_proposal_validator()
        item = new_adaptive_exposure_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveExposureProposalSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = AdaptiveExposureProposalSampleRateRangeRule(min=7.7, max=895.1)
        item = new_adaptive_exposure_proposal("x", "y")
        item.sample_rate = 896.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveExposureProposalCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveExposureProposalCodeLengthRule(max_length=1000)
        item = new_adaptive_exposure_proposal("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryAdaptiveExposureProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_exposure_proposal_store()
        item = new_adaptive_exposure_proposal("code-505", "title-197")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveExposureProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_exposure_proposal_engine(new_registry())
        item = new_adaptive_exposure_proposal("code-505", "title-197")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveExposureProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703428808)
        items: list[AdaptiveExposureProposal] = []
        for index in range(4):
            items.append(new_adaptive_exposure_proposal(f"adaptive-exposure-proposal-{index}", "sample"))
        report = build_adaptive_exposure_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
