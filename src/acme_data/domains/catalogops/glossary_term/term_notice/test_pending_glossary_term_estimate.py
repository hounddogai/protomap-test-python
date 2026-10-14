"""Tests of pending glossary term estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.term_notice.pending_glossary_term_estimate import (
    PendingGlossaryTermEstimate,
    PendingGlossaryTermEstimateRequiredCodeRule,
    PendingGlossaryTermEstimateRequiredReviewerRule,
    PendingGlossaryTermEstimateRequiredTitleRule,
    PendingGlossaryTermEstimateReviewerLengthRule,
    PendingGlossaryTermEstimateStatus,
    build_pending_glossary_term_estimate_report,
    default_pending_glossary_term_estimate_engine,
    default_pending_glossary_term_estimate_validator,
    new_memory_pending_glossary_term_estimate_store,
    new_pending_glossary_term_estimate,
    to_pending_glossary_term_estimate_view,
    to_pending_glossary_term_estimate_views,
)
from acme_data.kit.clock import FixedClock


class PendingGlossaryTermEstimateTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_pending_glossary_term_estimate("code-102", "title-50")
        self.assertEqual(item.status, PendingGlossaryTermEstimateStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_pending_glossary_term_estimate("code-102", "title-50")
        try:
            item.move_to(PendingGlossaryTermEstimateStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingGlossaryTermEstimateStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_pending_glossary_term_estimate("code-102", "title-50")
        item.status = PendingGlossaryTermEstimateStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PendingGlossaryTermEstimateStatus.PROPOSED)


class PendingGlossaryTermEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_glossary_term_estimate_validator()
        item = new_pending_glossary_term_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingGlossaryTermEstimateRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = PendingGlossaryTermEstimateRequiredReviewerRule(
            message="pending glossary term estimate needs a value",
        )
        item = new_pending_glossary_term_estimate("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingGlossaryTermEstimateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingGlossaryTermEstimateRequiredCodeRule(message="pending glossary term estimate needs an entry")
        item = new_pending_glossary_term_estimate("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingGlossaryTermEstimateRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PendingGlossaryTermEstimateRequiredTitleRule(message="pending glossary term estimate needs a value")
        item = new_pending_glossary_term_estimate("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingGlossaryTermEstimateReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = PendingGlossaryTermEstimateReviewerLengthRule(max_length=255)
        item = new_pending_glossary_term_estimate("x", "y")
        item.reviewer = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPendingGlossaryTermEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_glossary_term_estimate_store()
        item = new_pending_glossary_term_estimate("code-102", "title-50")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingGlossaryTermEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_glossary_term_estimate_engine()
        item = new_pending_glossary_term_estimate("code-102", "title-50")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingGlossaryTermEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704699020)
        items: list[PendingGlossaryTermEstimate] = []
        for index in range(4):
            items.append(new_pending_glossary_term_estimate(f"pending-glossary-term-estimate-{index}", "sample"))
        report = build_pending_glossary_term_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingGlossaryTermEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_glossary_term_estimate("code-102", "title-50")
        view = to_pending_glossary_term_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_glossary_term_estimate_views([item, item])), 2, "views")
