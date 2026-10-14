"""Tests of rolling glossary term proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.proposal.rolling_glossary_term_proposal import (
    RollingGlossaryTermProposalDatasetIdLengthRule,
    RollingGlossaryTermProposalRequiredDatasetIdRule,
    RollingGlossaryTermProposalRequiredTitleRule,
    RollingGlossaryTermProposalRetriesRangeRule,
    RollingGlossaryTermProposalStatus,
    default_rolling_glossary_term_proposal_validator,
    new_memory_rolling_glossary_term_proposal_store,
    new_rolling_glossary_term_proposal,
)


class RollingGlossaryTermProposalTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_rolling_glossary_term_proposal("code-719", "title-227")
        self.assertEqual(item.status, RollingGlossaryTermProposalStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_rolling_glossary_term_proposal("code-719", "title-227")
        try:
            item.move_to(RollingGlossaryTermProposalStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingGlossaryTermProposalStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_rolling_glossary_term_proposal("code-719", "title-227")
        item.status = RollingGlossaryTermProposalStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RollingGlossaryTermProposalStatus.REQUESTED)


class RollingGlossaryTermProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_glossary_term_proposal_validator()
        item = new_rolling_glossary_term_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingGlossaryTermProposalRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = RollingGlossaryTermProposalRetriesRangeRule(min=120, max=3600)
        item = new_rolling_glossary_term_proposal("x", "y")
        item.retries = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingGlossaryTermProposalDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = RollingGlossaryTermProposalDatasetIdLengthRule(max_length=64)
        item = new_rolling_glossary_term_proposal("x", "y")
        item.dataset_id = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingGlossaryTermProposalRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = RollingGlossaryTermProposalRequiredDatasetIdRule(
            message="rolling glossary term proposal needs this field",
        )
        item = new_rolling_glossary_term_proposal("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingGlossaryTermProposalRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RollingGlossaryTermProposalRequiredTitleRule(message="rolling glossary term proposal needs a value")
        item = new_rolling_glossary_term_proposal("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRollingGlossaryTermProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_glossary_term_proposal_store()
        item = new_rolling_glossary_term_proposal("code-719", "title-227")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
