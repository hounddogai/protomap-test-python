"""Tag policy agreements: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TagPolicyAgreementStatus(StrEnum):
    """Where a tag policy agreement is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class TagPolicyAgreement:
    """A tag policy agreement as the tag policy team keeps it."""

    code: str
    title: str
    capacity: int
    name: str
    null_ratio: float
    archived: bool
    tags: list[str]
    attempts: int
    status: TagPolicyAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TagPolicyAgreementStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: TagPolicyAgreementStatus) -> bool:
        match self.status:
            case TagPolicyAgreementStatus.REQUESTED:
                return next_ == TagPolicyAgreementStatus.EXPIRED
            case TagPolicyAgreementStatus.GRANTED:
                return next_ == TagPolicyAgreementStatus.REVOKED
            case TagPolicyAgreementStatus.REVOKED:
                return next_ == TagPolicyAgreementStatus.EXPIRED
        return False

    def move_to(self, next_: TagPolicyAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tag policy agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_volume(self) -> float:
        return round(self.null_ratio - float(self.capacity), 2)

    def copy(self) -> TagPolicyAgreement:
        return TagPolicyAgreement(
            code=self.code,
            title=self.title,
            capacity=self.capacity,
            name=self.name,
            null_ratio=self.null_ratio,
            archived=self.archived,
            tags=self.tags,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_tag_policy_agreement(code: str, title: str) -> TagPolicyAgreement:
    """Starts a tag policy agreement in status requested."""
    return TagPolicyAgreement(
        code=code,
        title=title,
        capacity=0,
        name="",
        null_ratio=0.0,
        archived=False,
        tags=[],
        attempts=0,
        status=TagPolicyAgreementStatus.REQUESTED,
    )


class TagPolicyAgreementRule(Protocol):
    """A rule a tag policy agreement must pass. Check returns its problems, or none."""

    def check(self, item: TagPolicyAgreement) -> list[str]: ...


@dataclass
class TagPolicyAgreementTitleLengthRule:
    max_length: int

    def check(self, item: TagPolicyAgreement) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicyAgreementTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: TagPolicyAgreement) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class TagPolicyAgreementCodeLengthRule:
    max_length: int

    def check(self, item: TagPolicyAgreement) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TagPolicyAgreementValidator:
    """Runs every rule of a tag policy agreement."""

    rules: list[TagPolicyAgreementRule]

    def validate(self, item: TagPolicyAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TagPolicyAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TagPolicyAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tag_policy_agreement_validator() -> TagPolicyAgreementValidator:
    return TagPolicyAgreementValidator(
        rules=[TagPolicyAgreementTitleLengthRule(max_length=3600), TagPolicyAgreementTagsLimitRule(max_count=64, banned=[]), TagPolicyAgreementCodeLengthRule(max_length=16)],
    )


class TagPolicyAgreementStore(Protocol):
    """Keeps tag policy agreements by code."""

    def find(self, code: str) -> TagPolicyAgreement | None: ...

    def save(self, item: TagPolicyAgreement) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TagPolicyAgreement]: ...


@dataclass
class MemoryTagPolicyAgreementStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TagPolicyAgreement]
    order: list[str]

    def find(self, code: str) -> TagPolicyAgreement | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TagPolicyAgreement) -> None:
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

    def list(self) -> list[TagPolicyAgreement]:
        out: list[TagPolicyAgreement] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tag_policy_agreement_store() -> TagPolicyAgreementStore:
    return MemoryTagPolicyAgreementStore(items={}, order=[])


@dataclass
class CachedTagPolicyAgreementStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTagPolicyAgreementStore
    entries: dict[str, TagPolicyAgreement]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TagPolicyAgreement | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TagPolicyAgreement | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TagPolicyAgreement) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TagPolicyAgreement]:
        return self.inner.list()


def new_cached_tag_policy_agreement_store(
    inner: MemoryTagPolicyAgreementStore,
    ttl: int,
    clock: Clock,
) -> TagPolicyAgreementStore:
    return CachedTagPolicyAgreementStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class TagPolicyAgreementQuery:
    """Selects tag policy agreements. Empty fields match all."""

    title: str
    min_attempts: int
    statuses: list[str]
    limit: int

    def matches(self, item: TagPolicyAgreement) -> bool:
        if self.title != "" and normalize(item.title) != normalize(self.title):
            return False
        if item.attempts < self.min_attempts:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TagPolicyAgreement]) -> list[TagPolicyAgreement]:
        matched: list[TagPolicyAgreement] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tag_policy_agreements(
    store: TagPolicyAgreementStore,
    query: TagPolicyAgreementQuery,
) -> list[TagPolicyAgreement]:
    return query.apply(store.list())


class TagPolicyAgreementStep(Protocol):
    """One step of the tag policy agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TagPolicyAgreement, value: float) -> float: ...


@dataclass
class TieredTagPolicyAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TagPolicyAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapTagPolicyAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TagPolicyAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TitleTagPolicyAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: TagPolicyAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TagPolicyAgreementEngine:
    """Runs the tag policy agreement steps in order and keeps a trace of each."""

    steps: list[TagPolicyAgreementStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TagPolicyAgreement) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TagPolicyAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tag_policy_agreement_engine() -> TagPolicyAgreementEngine:
    return TagPolicyAgreementEngine(
        steps=[TieredTagPolicyAgreementAdjuster(bounds=[812.0, 2880.0, 9202.0], rates=[1.01, 0.82, 1.12]), CapTagPolicyAgreementAdjuster(cap=27831.0), TitleTagPolicyAgreementAdjuster(factors={"online": 0.71})],
        trace=[],
        floor=4.8,
        ceiling=75279.4,
    )


@dataclass
class TagPolicyAgreementView:
    """How screens and exports show a tag policy agreement."""

    code_text: str
    title: str
    capacity: str
    name: str
    null_ratio: str
    archived: str
    attempts: str
    status_label: str


def to_tag_policy_agreement_view(item: TagPolicyAgreement) -> TagPolicyAgreementView:
    return TagPolicyAgreementView(
        code_text=item.code,
        title=item.title,
        capacity=str(item.capacity),
        name=truncate(item.name, 120),
        null_ratio=format(item.null_ratio, ".2f"),
        archived=f"{item.archived}",
        attempts=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_tag_policy_agreement_views(items: list[TagPolicyAgreement]) -> list[TagPolicyAgreementView]:
    views: list[TagPolicyAgreementView] = []
    for item in items:
        views.append(to_tag_policy_agreement_view(item))
    return views


def sum_tag_policy_agreement_view(view: TagPolicyAgreementView) -> float:
    parsed_capacity = int(view.capacity)
    parsed_null_ratio = float(view.null_ratio)
    parsed_attempts = int(view.attempts)
    return float(parsed_capacity) + parsed_null_ratio + float(parsed_attempts)


@dataclass
class TagPolicyAgreementReport:
    """Totals of tag policy agreements by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_tag_policy_agreement_report(
    title: str,
    items: list[TagPolicyAgreement],
    clock: Clock,
) -> TagPolicyAgreementReport:
    groups: dict[str, list[TagPolicyAgreement]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[TagPolicyAgreement] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return TagPolicyAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def tag_policy_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def tag_policy_agreement_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
