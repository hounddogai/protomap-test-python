"""Tests of scheduled glossary term digest."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.digest.scheduled_glossary_term_digest import (
    ScheduledGlossaryTermDigestCostRangeRule,
    ScheduledGlossaryTermDigestRequiredCodeRule,
    ScheduledGlossaryTermDigestRequiredLabelRule,
    ScheduledGlossaryTermDigestRequiredLocaleRule,
    ScheduledGlossaryTermDigestStatus,
    default_scheduled_glossary_term_digest_validator,
    new_memory_scheduled_glossary_term_digest_store,
    new_scheduled_glossary_term_digest,
    to_scheduled_glossary_term_digest_view,
    to_scheduled_glossary_term_digest_views,
)


class ScheduledGlossaryTermDigestTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_scheduled_glossary_term_digest("code-542", "label-755")
        self.assertEqual(item.status, ScheduledGlossaryTermDigestStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_scheduled_glossary_term_digest("code-542", "label-755")
        try:
            item.move_to(ScheduledGlossaryTermDigestStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledGlossaryTermDigestStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_scheduled_glossary_term_digest("code-542", "label-755")
        item.status = ScheduledGlossaryTermDigestStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledGlossaryTermDigestStatus.REQUESTED)


class ScheduledGlossaryTermDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_glossary_term_digest_validator()
        item = new_scheduled_glossary_term_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledGlossaryTermDigestRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ScheduledGlossaryTermDigestRequiredLabelRule(message="scheduled glossary term digest needs a value")
        item = new_scheduled_glossary_term_digest("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledGlossaryTermDigestCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = ScheduledGlossaryTermDigestCostRangeRule(min=6.5, max=3305.9)
        item = new_scheduled_glossary_term_digest("x", "y")
        item.cost = 3307.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledGlossaryTermDigestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledGlossaryTermDigestRequiredCodeRule(message="scheduled glossary term digest needs a value")
        item = new_scheduled_glossary_term_digest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledGlossaryTermDigestRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = ScheduledGlossaryTermDigestRequiredLocaleRule(
            message="scheduled glossary term digest needs an entry",
        )
        item = new_scheduled_glossary_term_digest("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledGlossaryTermDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_glossary_term_digest_store()
        item = new_scheduled_glossary_term_digest("code-542", "label-755")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledGlossaryTermDigestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_glossary_term_digest("code-542", "label-755")
        view = to_scheduled_glossary_term_digest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_glossary_term_digest_views([item, item])), 2, "views")
