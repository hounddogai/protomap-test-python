"""Rolling steward claims: the record, its validation rules, stores, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.tag_policy.digest.legacy_tag_policy_forecast import LegacyTagPolicyForecast
from acme_data.domains.catalogops.tag_policy.digest.scheduled_tag_policy_exception import (
    normalize_scheduled_tag_policy_exception_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RollingStewardClaimStatus(StrEnum):
    """Where a rolling steward claim is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class RollingStewardClaim:
    """One rolling steward claim, with what the planners need to act on it."""

    code: str
    label: str
    tags: list[str]
    bytes_scanned: int
    limit: int
    segment: str
    sample_rate: float
    country: str
    status: RollingStewardClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingStewardClaimStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: RollingStewardClaimStatus) -> bool:
        match self.status:
            case RollingStewardClaimStatus.REQUESTED:
                match next_:
                    case RollingStewardClaimStatus.GRANTED:
                        return True
                return False
            case RollingStewardClaimStatus.GRANTED:
                return next_ == RollingStewardClaimStatus.EXPIRED
            case RollingStewardClaimStatus.REVOKED:
                match next_:
                    case RollingStewardClaimStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingStewardClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling steward claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_total(self) -> float:
        return round(float(self.limit) * self.sample_rate, 2)

    def copy(self) -> RollingStewardClaim:
        return RollingStewardClaim(
            code=self.code,
            label=self.label,
            tags=self.tags,
            bytes_scanned=self.bytes_scanned,
            limit=self.limit,
            segment=self.segment,
            sample_rate=self.sample_rate,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_rolling_steward_claim(code: str, label: str) -> RollingStewardClaim:
    """Starts a rolling steward claim in status requested."""
    return RollingStewardClaim(
        code=code,
        label=label,
        tags=[],
        bytes_scanned=0,
        limit=0,
        segment="",
        sample_rate=0.0,
        country="",
        status=RollingStewardClaimStatus.REQUESTED,
    )


class RollingStewardClaimRule(Protocol):
    """A rule a rolling steward claim must pass. Check returns its problems, or none."""

    def check(self, item: RollingStewardClaim) -> list[str]: ...


@dataclass
class RollingStewardClaimSampleRateRangeRule:
    min: float
    max: float

    def check(self, item: RollingStewardClaim) -> list[str]:
        value = item.sample_rate
        if value < self.min or value > self.max:
            return [f"sample rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingStewardClaimCodeLengthRule:
    max_length: int

    def check(self, item: RollingStewardClaim) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingStewardClaimCodePrefixRule:
    prefix: str

    def check(self, item: RollingStewardClaim) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RollingStewardClaimRequiredCodeRule:
    message: str

    def check(self, item: RollingStewardClaim) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingStewardClaimBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: RollingStewardClaim) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingStewardClaimValidator:
    """Runs every rule of a rolling steward claim."""

    rules: list[RollingStewardClaimRule]

    def validate(self, item: RollingStewardClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RollingStewardClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingStewardClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_steward_claim_validator() -> RollingStewardClaimValidator:
    return RollingStewardClaimValidator(
        rules=[RollingStewardClaimSampleRateRangeRule(min=2.7, max=4065.3), RollingStewardClaimCodeLengthRule(max_length=255), RollingStewardClaimCodePrefixRule(prefix="REF"), RollingStewardClaimRequiredCodeRule(message="rolling steward claim needs this field"), RollingStewardClaimBytesScannedRangeRule(min=80, max=3600)],
    )


class RollingStewardClaimStore(Protocol):
    """Keeps rolling steward claims by code."""

    def find(self, code: str) -> RollingStewardClaim | None: ...

    def save(self, item: RollingStewardClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[RollingStewardClaim]: ...


@dataclass
class MemoryRollingStewardClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, RollingStewardClaim]
    order: list[str]

    def find(self, code: str) -> RollingStewardClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: RollingStewardClaim) -> None:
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

    def list(self) -> list[RollingStewardClaim]:
        out: list[RollingStewardClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_rolling_steward_claim_store() -> RollingStewardClaimStore:
    return MemoryRollingStewardClaimStore(items={}, order=[])


@dataclass
class CachedRollingStewardClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryRollingStewardClaimStore
    entries: dict[str, RollingStewardClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> RollingStewardClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> RollingStewardClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: RollingStewardClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[RollingStewardClaim]:
        return self.inner.list()


def new_cached_rolling_steward_claim_store(
    inner: MemoryRollingStewardClaimStore,
    ttl: int,
    clock: Clock,
) -> RollingStewardClaimStore:
    return CachedRollingStewardClaimStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class RollingStewardClaimQuery:
    """Selects rolling steward claims. Empty fields match all."""

    segment: str
    min_sample_rate: float
    statuses: list[str]
    limit: int

    def matches(self, item: RollingStewardClaim) -> bool:
        if self.segment != "" and normalize(item.segment) != normalize(self.segment):
            return False
        if item.sample_rate < self.min_sample_rate:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[RollingStewardClaim]) -> list[RollingStewardClaim]:
        matched: list[RollingStewardClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_rolling_steward_claims(
    store: RollingStewardClaimStore,
    query: RollingStewardClaimQuery,
) -> list[RollingStewardClaim]:
    return query.apply(store.list())


@dataclass
class RollingStewardClaimView:
    """How screens and exports show a rolling steward claim."""

    code: str
    label_text: str
    bytes_scanned: str
    limit: str
    segment: str
    sample_rate_text: str
    country_text: str
    status_label: str


def to_rolling_steward_claim_view(item: RollingStewardClaim) -> RollingStewardClaimView:
    return RollingStewardClaimView(
        code=item.code,
        label_text=truncate(item.label, 64),
        bytes_scanned=str(item.bytes_scanned),
        limit=str(item.limit),
        segment=item.segment,
        sample_rate_text=format(item.sample_rate, ".2f"),
        country_text=item.country,
        status_label=f"{item.status}".upper(),
    )


def to_rolling_steward_claim_views(items: list[RollingStewardClaim]) -> list[RollingStewardClaimView]:
    views: list[RollingStewardClaimView] = []
    for item in items:
        views.append(to_rolling_steward_claim_view(item))
    return views


def sum_rolling_steward_claim_view(view: RollingStewardClaimView) -> float:
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_limit = int(view.limit)
    parsed_sample_rate = float(view.sample_rate_text)
    return float(parsed_bytes_scanned) + float(parsed_limit) + parsed_sample_rate


@dataclass
class RollingStewardClaimReport:
    """Totals of rolling steward claims by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
        grand = 0.0
        for key in sorted(self.totals):
            total = self.totals[key]
            grand += total
        for key in sorted(self.totals):
            total = self.totals[key]
            try:
                table.add_row(
                    [key, str(self.counts.get(key, 0)), format(total, ".2f"), f"{percent(total, grand)}%"],
                )
            except ValueError:
                continue
        return table.render()


def build_rolling_steward_claim_report(
    title: str,
    items: list[RollingStewardClaim],
    clock: Clock,
) -> RollingStewardClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return RollingStewardClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_rolling_steward_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def normalize_rolling_steward_claim_code(code: str) -> str:
    """Puts a rolling steward claim code in its canonical RSC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RSC-"):
        return clean
    return f"RSC-{clean.replace(' ', '-')}"


def probe_rolling_steward_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("rolling-steward-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_legacy_tag_policy_forecasts_for_claim(items: list[LegacyTagPolicyForecast]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_load()
    return totals


def derive_rolling_steward_claims_from_forecast(items: list[LegacyTagPolicyForecast]) -> list[RollingStewardClaim]:
    out: list[RollingStewardClaim] = []
    for item in items:
        derived = new_rolling_steward_claim(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def merge_rolling_steward_claim(item: RollingStewardClaim) -> str:
    return normalize_scheduled_tag_policy_exception_code(item.code)
