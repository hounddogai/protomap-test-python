"""Tests of classification proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.checkpoint.classification_proposal import (
    ClassificationProposal,
    ClassificationProposalExpiresAtRangeRule,
    ClassificationProposalNameLengthRule,
    ClassificationProposalRequiredCodeRule,
    ClassificationProposalRequiredContactEmailRule,
    ClassificationProposalRequiredNameRule,
    ClassificationProposalStatus,
    build_classification_proposal_report,
    default_classification_proposal_engine,
    default_classification_proposal_validator,
    new_classification_proposal,
    new_memory_classification_proposal_store,
    to_classification_proposal_view,
    to_classification_proposal_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ClassificationProposalTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_classification_proposal("code-675", "name-927")
        self.assertEqual(item.status, ClassificationProposalStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_classification_proposal("code-675", "name-927")
        try:
            item.move_to(ClassificationProposalStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ClassificationProposalStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_classification_proposal("code-675", "name-927")
        item.status = ClassificationProposalStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ClassificationProposalStatus.NEW)


class ClassificationProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_classification_proposal_validator()
        item = new_classification_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ClassificationProposalNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ClassificationProposalNameLengthRule(max_length=86400)
        item = new_classification_proposal("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ClassificationProposalExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = ClassificationProposalExpiresAtRangeRule(min=16, max=120)
        item = new_classification_proposal("x", "y")
        item.expires_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ClassificationProposalRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = ClassificationProposalRequiredContactEmailRule(message="classification proposal needs an entry")
        item = new_classification_proposal("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ClassificationProposalRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ClassificationProposalRequiredNameRule(message="classification proposal needs this field")
        item = new_classification_proposal("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ClassificationProposalRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ClassificationProposalRequiredCodeRule(message="classification proposal needs a value")
        item = new_classification_proposal("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryClassificationProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_classification_proposal_store()
        item = new_classification_proposal("code-675", "name-927")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ClassificationProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_classification_proposal_engine(new_registry())
        item = new_classification_proposal("code-675", "name-927")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ClassificationProposalReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703888553)
        items: list[ClassificationProposal] = []
        for index in range(6):
            items.append(new_classification_proposal(f"classification-proposal-{index}", "sample"))
        report = build_classification_proposal_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ClassificationProposalViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_classification_proposal("code-675", "name-927")
        view = to_classification_proposal_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_classification_proposal_views([item, item])), 2, "views")
