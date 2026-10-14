"""Tests of shadow score."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.audit.shadow_score import (
    ShadowScoreStatus,
    new_shadow_score,
    to_shadow_score_view,
    to_shadow_score_views,
)


class ShadowScoreTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_shadow_score("code-94", "title-414")
        self.assertEqual(item.status, ShadowScoreStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_shadow_score("code-94", "title-414")
        try:
            item.move_to(ShadowScoreStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ShadowScoreStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_shadow_score("code-94", "title-414")
        item.status = ShadowScoreStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ShadowScoreStatus.CREATED)


class ShadowScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_shadow_score("code-94", "title-414")
        view = to_shadow_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_shadow_score_views([item, item])), 2, "views")
