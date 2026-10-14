"""Legacy certification reviews: the record, its validation rules, stores, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LegacyCertificationReviewStatus(StrEnum):
    """Where a legacy certification review is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class LegacyCertificationReview:
    """A legacy certification review as the certification team keeps it."""

    code: str
    label: str
    region: str
    reviewer: str
    watermark: int
    status: LegacyCertificationReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyCertificationReviewStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: LegacyCertificationReviewStatus) -> bool:
        match self.status:
            case LegacyCertificationReviewStatus.NEW:
                match next_:
                    case LegacyCertificationReviewStatus.DONE | LegacyCertificationReviewStatus.FAILED:
                        return True
                return False
            case LegacyCertificationReviewStatus.QUEUED:
                match next_:
                    case LegacyCertificationReviewStatus.FAILED:
                        return True
                return False
            case LegacyCertificationReviewStatus.RUNNING:
                return next_ == LegacyCertificationReviewStatus.DONE or next_ == LegacyCertificationReviewStatus.FAILED
            case LegacyCertificationReviewStatus.DONE:
                match next_:
                    case LegacyCertificationReviewStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyCertificationReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy certification review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def measured_value(self) -> float:
        return float(self.watermark)

    def copy(self) -> LegacyCertificationReview:
        return LegacyCertificationReview(
            code=self.code,
            label=self.label,
            region=self.region,
            reviewer=self.reviewer,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_legacy_certification_review(code: str, label: str) -> LegacyCertificationReview:
    """Starts a legacy certification review in status new."""
    return LegacyCertificationReview(
        code=code,
        label=label,
        region="",
        reviewer="",
        watermark=0,
        status=LegacyCertificationReviewStatus.NEW,
    )


class LegacyCertificationReviewRule(Protocol):
    """A rule a legacy certification review must pass. Check returns its problems, or none."""

    def check(self, item: LegacyCertificationReview) -> list[str]: ...


@dataclass
class LegacyCertificationReviewCodePrefixRule:
    prefix: str

    def check(self, item: LegacyCertificationReview) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LegacyCertificationReviewAllowedReviewerRule:
    allowed: list[str]

    def check(self, item: LegacyCertificationReview) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.reviewer) in self.allowed:
            return [f"reviewer {item.reviewer} is expired"]
        return []


@dataclass
class LegacyCertificationReviewRequiredRegionRule:
    message: str

    def check(self, item: LegacyCertificationReview) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyCertificationReviewRequiredReviewerRule:
    message: str

    def check(self, item: LegacyCertificationReview) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyCertificationReviewRequiredCodeRule:
    message: str

    def check(self, item: LegacyCertificationReview) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyCertificationReviewReviewerLengthRule:
    max_length: int

    def check(self, item: LegacyCertificationReview) -> list[str]:
        size = len(item.reviewer)
        if size > self.max_length:
            return [f"reviewer is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyCertificationReviewValidator:
    """Runs every rule of a legacy certification review."""

    rules: list[LegacyCertificationReviewRule]

    def validate(self, item: LegacyCertificationReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyCertificationReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyCertificationReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_certification_review_validator() -> LegacyCertificationReviewValidator:
    return LegacyCertificationReviewValidator(
        rules=[LegacyCertificationReviewCodePrefixRule(prefix="OPS"), LegacyCertificationReviewAllowedReviewerRule(allowed=["lenient", "batched"]), LegacyCertificationReviewRequiredRegionRule(message="legacy certification review needs this field"), LegacyCertificationReviewRequiredReviewerRule(message="legacy certification review needs this field"), LegacyCertificationReviewRequiredCodeRule(message="legacy certification review needs an entry"), LegacyCertificationReviewReviewerLengthRule(max_length=3600)],
    )


class LegacyCertificationReviewStore(Protocol):
    """Keeps legacy certification reviews by code."""

    def find(self, code: str) -> LegacyCertificationReview | None: ...

    def save(self, item: LegacyCertificationReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[LegacyCertificationReview]: ...


@dataclass
class MemoryLegacyCertificationReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, LegacyCertificationReview]
    order: list[str]

    def find(self, code: str) -> LegacyCertificationReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: LegacyCertificationReview) -> None:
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

    def list(self) -> list[LegacyCertificationReview]:
        out: list[LegacyCertificationReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_legacy_certification_review_store() -> LegacyCertificationReviewStore:
    return MemoryLegacyCertificationReviewStore(items={}, order=[])


@dataclass
class CachedLegacyCertificationReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryLegacyCertificationReviewStore
    entries: dict[str, LegacyCertificationReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> LegacyCertificationReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> LegacyCertificationReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: LegacyCertificationReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[LegacyCertificationReview]:
        return self.inner.list()


def new_cached_legacy_certification_review_store(
    inner: MemoryLegacyCertificationReviewStore,
    ttl: int,
    clock: Clock,
) -> LegacyCertificationReviewStore:
    return CachedLegacyCertificationReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class LegacyCertificationReviewQuery:
    """Selects legacy certification reviews. Empty fields match all."""

    region: str
    min_watermark: int
    statuses: list[str]
    limit: int

    def matches(self, item: LegacyCertificationReview) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.watermark < self.min_watermark:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[LegacyCertificationReview]) -> list[LegacyCertificationReview]:
        matched: list[LegacyCertificationReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_legacy_certification_reviews(
    store: LegacyCertificationReviewStore,
    query: LegacyCertificationReviewQuery,
) -> list[LegacyCertificationReview]:
    return query.apply(store.list())


@dataclass
class LegacyCertificationReviewView:
    """How screens and exports show a legacy certification review."""

    code_text: str
    label_text: str
    region: str
    reviewer_text: str
    watermark_text: str
    status_label: str


def to_legacy_certification_review_view(item: LegacyCertificationReview) -> LegacyCertificationReviewView:
    return LegacyCertificationReviewView(
        code_text=item.code,
        label_text=truncate(item.label, 120),
        region=truncate(item.region, 64),
        reviewer_text=item.reviewer,
        watermark_text=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_legacy_certification_review_views(
    items: list[LegacyCertificationReview],
) -> list[LegacyCertificationReviewView]:
    views: list[LegacyCertificationReviewView] = []
    for item in items:
        views.append(to_legacy_certification_review_view(item))
    return views


def sum_legacy_certification_review_view(view: LegacyCertificationReviewView) -> float:
    parsed_watermark = int(view.watermark_text)
    return float(parsed_watermark)


@dataclass
class LegacyCertificationReviewReport:
    """Totals of legacy certification reviews by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_legacy_certification_review_report(
    title: str,
    items: list[LegacyCertificationReview],
    clock: Clock,
) -> LegacyCertificationReviewReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return LegacyCertificationReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_legacy_certification_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("legacy-certification-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_legacy_certification_review(score: float) -> str:
    """Names the band a legacy certification review score falls in."""
    if score < 17.4:
        return "medium"
    if score < 18.7:
        return "minimal"
    if score < 47.0:
        return "critical"
    return "watch"


def legacy_certification_review_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"
