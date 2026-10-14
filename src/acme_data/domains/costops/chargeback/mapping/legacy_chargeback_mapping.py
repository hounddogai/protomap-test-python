"""Legacy chargeback mappings: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyChargebackMappingStatus(StrEnum):
    """Where a legacy chargeback mapping is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LegacyChargebackMapping:
    """One legacy chargeback mapping, with what the planners need to act on it."""

    code: str
    label: str
    dataset_id: str
    amount: float
    bytes_scanned: int
    version: int
    owner_team: str
    unit: str
    tags: list[str]
    summary: str
    status: LegacyChargebackMappingStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyChargebackMappingStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LegacyChargebackMappingStatus) -> bool:
        match self.status:
            case LegacyChargebackMappingStatus.DRAFT:
                match next_:
                    case LegacyChargebackMappingStatus.CLOSED:
                        return True
                return False
            case LegacyChargebackMappingStatus.PENDING:
                return next_ == LegacyChargebackMappingStatus.SUSPENDED or next_ == LegacyChargebackMappingStatus.CLOSED
            case LegacyChargebackMappingStatus.ACTIVE:
                return next_ == LegacyChargebackMappingStatus.SUSPENDED or next_ == LegacyChargebackMappingStatus.CLOSED
            case LegacyChargebackMappingStatus.SUSPENDED:
                match next_:
                    case LegacyChargebackMappingStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyChargebackMappingStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy chargeback mapping {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_load(self) -> float:
        return round(self.amount - float(self.version), 2)

    def copy(self) -> LegacyChargebackMapping:
        return LegacyChargebackMapping(
            code=self.code,
            label=self.label,
            dataset_id=self.dataset_id,
            amount=self.amount,
            bytes_scanned=self.bytes_scanned,
            version=self.version,
            owner_team=self.owner_team,
            unit=self.unit,
            tags=self.tags,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_legacy_chargeback_mapping(code: str, label: str) -> LegacyChargebackMapping:
    """Starts a legacy chargeback mapping in status draft."""
    return LegacyChargebackMapping(
        code=code,
        label=label,
        dataset_id="",
        amount=0.0,
        bytes_scanned=0,
        version=0,
        owner_team="",
        unit="",
        tags=[],
        summary="",
        status=LegacyChargebackMappingStatus.DRAFT,
    )


class LegacyChargebackMappingRule(Protocol):
    """A rule a legacy chargeback mapping must pass. Check returns its problems, or none."""

    def check(self, item: LegacyChargebackMapping) -> list[str]: ...


@dataclass
class LegacyChargebackMappingAllowedLabelRule:
    allowed: list[str]

    def check(self, item: LegacyChargebackMapping) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is expired"]
        return []


@dataclass
class LegacyChargebackMappingDatasetIdLengthRule:
    max_length: int

    def check(self, item: LegacyChargebackMapping) -> list[str]:
        size = len(item.dataset_id)
        if size > self.max_length:
            return [f"dataset id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyChargebackMappingTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: LegacyChargebackMapping) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class LegacyChargebackMappingBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: LegacyChargebackMapping) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class LegacyChargebackMappingValidator:
    """Runs every rule of a legacy chargeback mapping."""

    rules: list[LegacyChargebackMappingRule]

    def validate(self, item: LegacyChargebackMapping) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyChargebackMapping) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyChargebackMapping]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_chargeback_mapping_validator() -> LegacyChargebackMappingValidator:
    return LegacyChargebackMappingValidator(
        rules=[LegacyChargebackMappingAllowedLabelRule(allowed=["regional", "pending", "manual"]), LegacyChargebackMappingDatasetIdLengthRule(max_length=1000), LegacyChargebackMappingTagsLimitRule(max_count=120, banned=["strict", "batched", "seasonal"]), LegacyChargebackMappingBytesScannedRangeRule(min=1000, max=1000)],
    )


class LegacyChargebackMappingStore(Protocol):
    """Keeps legacy chargeback mappings by code."""

    def find(self, code: str) -> LegacyChargebackMapping | None: ...

    def save(self, item: LegacyChargebackMapping) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyChargebackMapping]: ...


@dataclass
class MemoryLegacyChargebackMappingStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyChargebackMapping]
    order: list[str]

    def find(self, code: str) -> LegacyChargebackMapping | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyChargebackMapping) -> None:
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

    def list(self) -> list[LegacyChargebackMapping]:
        out: list[LegacyChargebackMapping] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_chargeback_mapping_store() -> LegacyChargebackMappingStore:
    return MemoryLegacyChargebackMappingStore(items={}, order=[])


@dataclass
class CachedLegacyChargebackMappingStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyChargebackMappingStore
    entries: dict[str, LegacyChargebackMapping]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyChargebackMapping | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyChargebackMapping | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyChargebackMapping) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyChargebackMapping]:
        return self.inner.list()


def new_cached_legacy_chargeback_mapping_store(
    inner: MemoryLegacyChargebackMappingStore,
    ttl: int,
    clock: Clock,
) -> LegacyChargebackMappingStore:
    return CachedLegacyChargebackMappingStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyChargebackMappingQuery:
    """Selects legacy chargeback mappings. Empty fields match all."""

    owner_team: str
    min_bytes_scanned: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyChargebackMapping) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.bytes_scanned < self.min_bytes_scanned:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyChargebackMapping]) -> list[LegacyChargebackMapping]:
        matched: list[LegacyChargebackMapping] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_chargeback_mappings(
    store: LegacyChargebackMappingStore,
    query: LegacyChargebackMappingQuery,
) -> list[LegacyChargebackMapping]:
    return query.apply(store.list())


@dataclass
class LegacyChargebackMappingView:
    """How screens and exports show a legacy chargeback mapping."""

    code: str
    label: str
    dataset_id: str
    amount: str
    bytes_scanned: str
    version_text: str
    owner_team_text: str
    unit_text: str
    summary: str
    status_label: str


def to_legacy_chargeback_mapping_view(item: LegacyChargebackMapping) -> LegacyChargebackMappingView:
    return LegacyChargebackMappingView(
        code=truncate(item.code, 64),
        label=truncate(item.label, 80),
        dataset_id=item.dataset_id,
        amount=format(item.amount, ".2f"),
        bytes_scanned=str(item.bytes_scanned),
        version_text=str(item.version),
        owner_team_text=item.owner_team,
        unit_text=item.unit,
        summary=item.summary,
        status_label=f"{item.status}".upper(),
    )


def to_legacy_chargeback_mapping_views(items: list[LegacyChargebackMapping]) -> list[LegacyChargebackMappingView]:
    views: list[LegacyChargebackMappingView] = []
    for item in items:
        views.append(to_legacy_chargeback_mapping_view(item))
    return views


def sum_legacy_chargeback_mapping_view(view: LegacyChargebackMappingView) -> float:
    parsed_amount = float(view.amount)
    parsed_bytes_scanned = int(view.bytes_scanned)
    parsed_version = int(view.version_text)
    return parsed_amount + float(parsed_bytes_scanned) + float(parsed_version)


@dataclass
class LegacyChargebackMappingReport:
    """Totals of legacy chargeback mappings by owner team."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["owner team", "count", "total", "share"])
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


def build_legacy_chargeback_mapping_report(
    title: str,
    items: list[LegacyChargebackMapping],
    clock: Clock,
) -> LegacyChargebackMappingReport:
    groups: dict[str, list[LegacyChargebackMapping]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyChargebackMapping] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return LegacyChargebackMappingReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def legacy_chargeback_mapping_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def legacy_chargeback_mapping_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.24
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_legacy_chargeback_mapping() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-chargeback-mapping")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_legacy_chargeback_mapping_code(code: str) -> str:
    """Puts a legacy chargeback mapping code in its canonical LCM- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("LCM-"):
        return clean
    return f"LCM-{clean.replace(' ', '-')}"
