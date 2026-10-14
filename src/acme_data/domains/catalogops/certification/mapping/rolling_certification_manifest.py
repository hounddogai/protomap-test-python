"""Rolling certification manifests: the record, its views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.domains.catalogops.glossary_term.adjustment.adaptive_glossary_term_template import (
    AdaptiveGlossaryTermTemplate,
)
from acme_data.domains.catalogops.glossary_term.adjustment.tiered_glossary_term_bundle import (
    tiered_glossary_term_bundle_weight,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.text import normalize, truncate


class RollingCertificationManifestStatus(StrEnum):
    """Where a rolling certification manifest is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class RollingCertificationManifest:
    """One rolling certification manifest, with what the planners need to act on it."""

    code: str
    name: str
    notes: str
    margin: float
    retries: int
    archived: bool
    discount: float
    job_id: str
    score: float
    status: RollingCertificationManifestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingCertificationManifestStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: RollingCertificationManifestStatus) -> bool:
        match self.status:
            case RollingCertificationManifestStatus.OPEN:
                match next_:
                    case RollingCertificationManifestStatus.RESOLVED | RollingCertificationManifestStatus.REOPENED:
                        return True
                return False
            case RollingCertificationManifestStatus.IN_REVIEW:
                return next_ == RollingCertificationManifestStatus.RESOLVED or next_ == RollingCertificationManifestStatus.REOPENED
            case RollingCertificationManifestStatus.RESOLVED:
                match next_:
                    case RollingCertificationManifestStatus.REOPENED | RollingCertificationManifestStatus.ARCHIVED:
                        return True
                return False
            case RollingCertificationManifestStatus.REOPENED:
                return next_ == RollingCertificationManifestStatus.ARCHIVED
        return False

    def move_to(self, next_: RollingCertificationManifestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling certification manifest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'rolling certification manifest'} {self.code}"

    def adjusted_volume(self) -> float:
        return round(self.score - self.discount, 2)

    def copy(self) -> RollingCertificationManifest:
        return RollingCertificationManifest(
            code=self.code,
            name=self.name,
            notes=self.notes,
            margin=self.margin,
            retries=self.retries,
            archived=self.archived,
            discount=self.discount,
            job_id=self.job_id,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rolling_certification_manifest(code: str, name: str) -> RollingCertificationManifest:
    """Starts a rolling certification manifest in status open."""
    return RollingCertificationManifest(
        code=code,
        name=name,
        notes="",
        margin=0.0,
        retries=0,
        archived=False,
        discount=0.0,
        job_id="",
        score=0.0,
        status=RollingCertificationManifestStatus.OPEN,
    )


@dataclass
class RollingCertificationManifestView:
    """How screens and exports show a rolling certification manifest."""

    code: str
    name: str
    notes: str
    margin: str
    retries: str
    archived: str
    discount: str
    job_id: str
    score: str
    status_label: str


def to_rolling_certification_manifest_view(item: RollingCertificationManifest) -> RollingCertificationManifestView:
    return RollingCertificationManifestView(
        code=truncate(item.code, 80),
        name=item.name,
        notes=item.notes,
        margin=format(item.margin, ".2f"),
        retries=str(item.retries),
        archived=f"{item.archived}",
        discount=format(item.discount, ".2f"),
        job_id=truncate(item.job_id, 64),
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_certification_manifest_views(
    items: list[RollingCertificationManifest],
) -> list[RollingCertificationManifestView]:
    views: list[RollingCertificationManifestView] = []
    for item in items:
        views.append(to_rolling_certification_manifest_view(item))
    return views


def sum_rolling_certification_manifest_view(view: RollingCertificationManifestView) -> float:
    parsed_margin = float(view.margin)
    parsed_retries = int(view.retries)
    parsed_discount = float(view.discount)
    return parsed_margin + float(parsed_retries) + parsed_discount


def classify_rolling_certification_manifest(score: float) -> str:
    """Names the band a rolling certification manifest score falls in."""
    if score < 40.2:
        return "low"
    if score < 53.3:
        return "watch"
    if score < 60.4:
        return "high"
    return "medium"


def merge_rolling_certification_manifest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_adaptive_glossary_term_templates_for_manifest(
    items: list[AdaptiveGlossaryTermTemplate],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_rolling_certification_manifests_from_template(
    items: list[AdaptiveGlossaryTermTemplate],
) -> list[RollingCertificationManifest]:
    out: list[RollingCertificationManifest] = []
    for item in items:
        derived = new_rolling_certification_manifest(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def merge_rolling_certification_manifest(item: RollingCertificationManifest) -> float:
    return tiered_glossary_term_bundle_weight(7, True)
