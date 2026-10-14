"""Analysis audits: the record, its views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.domains.experimentation.guardrail.targets.adaptive_guardrail_claim import AdaptiveGuardrailClaim
from acme_data.domains.experimentation.guardrail.targets.guardrail_notice import normalize_guardrail_notice_code
from acme_data.domains.experimentation.metric.targets.legacy_metric_preference import LegacyMetricPreference
from acme_data.domains.experimentation.metric.targets.metric_entry import metric_entry_weight
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class AnalysisAuditStatus(StrEnum):
    """Where a analysis audit is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AnalysisAudit:
    """One analysis audit, with what the planners need to act on it."""

    code: str
    name: str
    owner_team: str
    quantity: int
    freshness_hours: int
    watermark: int
    description: str
    country: str
    status: AnalysisAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AnalysisAuditStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AnalysisAuditStatus) -> bool:
        match self.status:
            case AnalysisAuditStatus.CREATED:
                return next_ == AnalysisAuditStatus.RETIRED
            case AnalysisAuditStatus.VALIDATED:
                return next_ == AnalysisAuditStatus.PUBLISHED or next_ == AnalysisAuditStatus.RETIRED
            case AnalysisAuditStatus.PUBLISHED:
                match next_:
                    case AnalysisAuditStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AnalysisAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"analysis audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_value(self) -> float:
        return round(float(self.quantity) * float(self.watermark), 2)

    def copy(self) -> AnalysisAudit:
        return AnalysisAudit(
            code=self.code,
            name=self.name,
            owner_team=self.owner_team,
            quantity=self.quantity,
            freshness_hours=self.freshness_hours,
            watermark=self.watermark,
            description=self.description,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_analysis_audit(code: str, name: str) -> AnalysisAudit:
    """Starts a analysis audit in status created."""
    return AnalysisAudit(
        code=code,
        name=name,
        owner_team="",
        quantity=0,
        freshness_hours=0,
        watermark=0,
        description="",
        country="",
        status=AnalysisAuditStatus.CREATED,
    )


@dataclass
class AnalysisAuditView:
    """How screens and exports show a analysis audit."""

    code: str
    name: str
    owner_team: str
    quantity_text: str
    freshness_hours: str
    watermark_text: str
    description_text: str
    country_text: str
    status_label: str


def to_analysis_audit_view(item: AnalysisAudit) -> AnalysisAuditView:
    return AnalysisAuditView(
        code=truncate(item.code, 40),
        name=item.name,
        owner_team=item.owner_team,
        quantity_text=str(item.quantity),
        freshness_hours=str(item.freshness_hours),
        watermark_text=str(item.watermark),
        description_text=truncate(item.description, 120),
        country_text=item.country,
        status_label=f"{item.status}".upper(),
    )


def to_analysis_audit_views(items: list[AnalysisAudit]) -> list[AnalysisAuditView]:
    views: list[AnalysisAuditView] = []
    for item in items:
        views.append(to_analysis_audit_view(item))
    return views


def sum_analysis_audit_view(view: AnalysisAuditView) -> float:
    parsed_quantity = int(view.quantity_text)
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_watermark = int(view.watermark_text)
    return float(parsed_quantity) + float(parsed_freshness_hours) + float(parsed_watermark)


def normalize_analysis_audit_code(code: str) -> str:
    """Puts a analysis audit code in its canonical AA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AA-"):
        return clean
    return f"AA-{clean.replace(' ', '-')}"


def probe_analysis_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("analysis-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_legacy_metric_preferences_for_audit(items: list[LegacyMetricPreference]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_analysis_audits_from_preference(items: list[LegacyMetricPreference]) -> list[AnalysisAudit]:
    out: list[AnalysisAudit] = []
    for item in items:
        derived = new_analysis_audit(item.code + "-draft", item.label())
        out.append(derived)
    return out


def rank_analysis_audit(item: AnalysisAudit) -> float:
    return metric_entry_weight(3, True)


def summarize_adaptive_guardrail_claims_for_audit(items: list[AdaptiveGuardrailClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_analysis_audits_from_claim(items: list[AdaptiveGuardrailClaim]) -> list[AnalysisAudit]:
    out: list[AnalysisAudit] = []
    for item in items:
        derived = new_analysis_audit(item.code + "-plan", item.label())
        out.append(derived)
    return out


def rank_analysis_audit_extra(item: AnalysisAudit) -> str:
    return normalize_guardrail_notice_code(item.code)
