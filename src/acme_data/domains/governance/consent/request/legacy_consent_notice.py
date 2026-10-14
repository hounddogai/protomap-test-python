"""Legacy consent notices: the record, its validation rules, stores, calculation, views, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.manual_audit_manifest.batched_audit_agreement import BatchedAuditAgreement
from acme_data.domains.governance.audit.manual_audit_manifest.weighted_audit_manifest import (
    classify_weighted_audit_manifest,
)
from acme_data.domains.governance.consent.schedule.primary_consent_segment import PrimaryConsentSegment
from acme_data.domains.governance.consent.schedule.strict_consent_preference import strict_consent_preference_bucket
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, take
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class LegacyConsentNoticeStatus(StrEnum):
    """Where a legacy consent notice is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LegacyConsentNotice:
    """One legacy consent notice, with what the planners need to act on it."""

    code: str
    label: str
    retries: int
    summary: str
    title: str
    sample_rate: float
    status: LegacyConsentNoticeStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyConsentNoticeStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LegacyConsentNoticeStatus) -> bool:
        match self.status:
            case LegacyConsentNoticeStatus.NEW:
                match next_:
                    case LegacyConsentNoticeStatus.DONE | LegacyConsentNoticeStatus.FAILED:
                        return True
                return False
            case LegacyConsentNoticeStatus.QUEUED:
                return next_ == LegacyConsentNoticeStatus.FAILED
            case LegacyConsentNoticeStatus.RUNNING:
                return next_ == LegacyConsentNoticeStatus.FAILED
            case LegacyConsentNoticeStatus.DONE:
                match next_:
                    case LegacyConsentNoticeStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyConsentNoticeStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy consent notice {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_total(self) -> float:
        return round(float(self.retries) - self.sample_rate, 2)

    def copy(self) -> LegacyConsentNotice:
        return LegacyConsentNotice(
            code=self.code,
            label=self.label,
            retries=self.retries,
            summary=self.summary,
            title=self.title,
            sample_rate=self.sample_rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_legacy_consent_notice(code: str, label: str) -> LegacyConsentNotice:
    """Starts a legacy consent notice in status new."""
    return LegacyConsentNotice(
        code=code,
        label=label,
        retries=0,
        summary="",
        title="",
        sample_rate=0.0,
        status=LegacyConsentNoticeStatus.NEW,
    )


class LegacyConsentNoticeRule(Protocol):
    """A rule a legacy consent notice must pass. Check returns its problems, or none."""

    def check(self, item: LegacyConsentNotice) -> list[str]: ...


@dataclass
class LegacyConsentNoticeRequiredCodeRule:
    message: str

    def check(self, item: LegacyConsentNotice) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyConsentNoticeRequiredTitleRule:
    message: str

    def check(self, item: LegacyConsentNotice) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyConsentNoticeAllowedLabelRule:
    allowed: list[str]

    def check(self, item: LegacyConsentNotice) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is missing"]
        return []


@dataclass
class LegacyConsentNoticeRequiredLabelRule:
    message: str

    def check(self, item: LegacyConsentNotice) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyConsentNoticeCodePrefixRule:
    prefix: str

    def check(self, item: LegacyConsentNotice) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyConsentNoticeRetriesRangeRule:
    min: int
    max: int

    def check(self, item: LegacyConsentNotice) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class LegacyConsentNoticeValidator:
    """Runs every rule of a legacy consent notice."""

    rules: list[LegacyConsentNoticeRule]

    def validate(self, item: LegacyConsentNotice) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyConsentNotice) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyConsentNotice]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_consent_notice_validator() -> LegacyConsentNoticeValidator:
    return LegacyConsentNoticeValidator(
        rules=[LegacyConsentNoticeRequiredCodeRule(message="legacy consent notice needs this field"), LegacyConsentNoticeRequiredTitleRule(message="legacy consent notice needs this field"), LegacyConsentNoticeAllowedLabelRule(allowed=[]), LegacyConsentNoticeRequiredLabelRule(message="legacy consent notice needs this field"), LegacyConsentNoticeCodePrefixRule(prefix="REF"), LegacyConsentNoticeRetriesRangeRule(min=1000, max=1000)],
    )


class LegacyConsentNoticeStore(Protocol):
    """Keeps legacy consent notices by code."""

    def find(self, code: str) -> LegacyConsentNotice | None: ...

    def save(self, item: LegacyConsentNotice) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyConsentNotice]: ...


@dataclass
class MemoryLegacyConsentNoticeStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyConsentNotice]
    order: list[str]

    def find(self, code: str) -> LegacyConsentNotice | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyConsentNotice) -> None:
        if item.code not in self.items:
            self.order.append(item.code)
        self.items[item.code] = item

    def remove(self, code: str) -> bool:
        if code not in self.items:
            return False
        self.items.pop(code, None)
        kept: list[str] = []
        for existing in self.order:
            if existing != code:
                kept.append(existing)
        self.order = kept
        return True

    def list(self) -> list[LegacyConsentNotice]:
        out: list[LegacyConsentNotice] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_consent_notice_store() -> LegacyConsentNoticeStore:
    return MemoryLegacyConsentNoticeStore(items={}, order=[])


@dataclass
class CachedLegacyConsentNoticeStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyConsentNoticeStore
    entries: dict[str, LegacyConsentNotice]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyConsentNotice | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyConsentNotice | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyConsentNotice) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyConsentNotice]:
        return self.inner.list()


def new_cached_legacy_consent_notice_store(
    inner: MemoryLegacyConsentNoticeStore,
    ttl: int,
    clock: Clock,
) -> LegacyConsentNoticeStore:
    return CachedLegacyConsentNoticeStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyConsentNoticeQuery:
    """Selects legacy consent notices. Empty fields match all."""

    label: str
    min_retries: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyConsentNotice) -> bool:
        if self.label != "" and normalize(item.label) != normalize(self.label):
            return False
        if item.retries < self.min_retries:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyConsentNotice]) -> list[LegacyConsentNotice]:
        matched: list[LegacyConsentNotice] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_consent_notices(
    store: LegacyConsentNoticeStore,
    query: LegacyConsentNoticeQuery,
) -> list[LegacyConsentNotice]:
    return query.apply(store.list())


class LegacyConsentNoticeAdjuster(Protocol):
    """One step of the legacy consent notice calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LegacyConsentNotice, value: float) -> float: ...


@dataclass
class LegacyConsentNoticeSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: LegacyConsentNotice, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class RoundingLegacyConsentNoticeAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LegacyConsentNotice, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredLegacyConsentNoticeAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LegacyConsentNotice, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapLegacyConsentNoticeAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LegacyConsentNotice, value: float) -> float:
        return min(value, self.cap)


@dataclass
class LegacyConsentNoticeEngine:
    """Runs the legacy consent notice steps in order and keeps a trace of each."""

    steps: list[LegacyConsentNoticeAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LegacyConsentNotice) -> float:
        current = item.net_total()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LegacyConsentNotice]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_legacy_consent_notice_engine() -> LegacyConsentNoticeEngine:
    return LegacyConsentNoticeEngine(
        steps=[LegacyConsentNoticeSampleRateOffsetAdjuster(weight=0.96), RoundingLegacyConsentNoticeAdjuster(step=0.25), TieredLegacyConsentNoticeAdjuster(bounds=[2758.0, 5932.0, 7244.0, 9118.0], rates=[1.16, 1.1, 0.94, 0.99]), CapLegacyConsentNoticeAdjuster(cap=15926.0)],
        trace=[],
        floor=0.4,
        ceiling=42077.4,
    )


@dataclass
class LegacyConsentNoticeView:
    """How screens and exports show a legacy consent notice."""

    code: str
    label: str
    retries_text: str
    summary_text: str
    title_text: str
    sample_rate: str
    status_label: str


def to_legacy_consent_notice_view(item: LegacyConsentNotice) -> LegacyConsentNoticeView:
    return LegacyConsentNoticeView(
        code=truncate(item.code, 40),
        label=item.label,
        retries_text=str(item.retries),
        summary_text=item.summary,
        title_text=truncate(item.title, 120),
        sample_rate=format(item.sample_rate, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_consent_notice_views(items: list[LegacyConsentNotice]) -> list[LegacyConsentNoticeView]:
    views: list[LegacyConsentNoticeView] = []
    for item in items:
        views.append(to_legacy_consent_notice_view(item))
    return views


def sum_legacy_consent_notice_view(view: LegacyConsentNoticeView) -> float:
    parsed_retries = int(view.retries_text)
    parsed_sample_rate = float(view.sample_rate)
    return float(parsed_retries) + parsed_sample_rate


def normalize_legacy_consent_notice_code(code: str) -> str:
    """Puts a legacy consent notice code in its canonical LCN- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LCN-"):
        return clean
    return f"LCN-{clean.replace(' ', '-')}"


def legacy_consent_notice_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def summarize_batched_audit_agreements_for_notice(items: list[BatchedAuditAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_legacy_consent_notices_from_agreement(items: list[BatchedAuditAgreement]) -> list[LegacyConsentNotice]:
    out: list[LegacyConsentNotice] = []
    for item in items:
        derived = new_legacy_consent_notice(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def resolve_legacy_consent_notice(item: LegacyConsentNotice) -> str:
    return classify_weighted_audit_manifest(item.net_total())


def summarize_primary_consent_segments_for_notice(items: list[PrimaryConsentSegment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_legacy_consent_notices_from_segment(items: list[PrimaryConsentSegment]) -> list[LegacyConsentNotice]:
    out: list[LegacyConsentNotice] = []
    for item in items:
        derived = new_legacy_consent_notice(item.code + "-draft", item.label())
        out.append(derived)
    return out


def balance_legacy_consent_notice(item: LegacyConsentNotice) -> str:
    return strict_consent_preference_bucket(item.net_total())
