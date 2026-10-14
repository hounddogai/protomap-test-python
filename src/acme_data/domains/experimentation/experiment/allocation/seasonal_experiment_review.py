"""Seasonal experiment reviews: the record, its validation rules, stores, views, reports, workflow, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class SeasonalExperimentReviewStatus(StrEnum):
    """Where a seasonal experiment review is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class SeasonalExperimentReview:
    """A seasonal experiment review as the experiment team keeps it."""

    code: str
    label: str
    freshness_hours: int
    region: str
    batch_size: int
    contact_email: str
    owner_id: str
    version: int
    discount: float
    maximum: float
    status: SeasonalExperimentReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case SeasonalExperimentReviewStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: SeasonalExperimentReviewStatus) -> bool:
        match self.status:
            case SeasonalExperimentReviewStatus.PROPOSED:
                match next_:
                    case SeasonalExperimentReviewStatus.APPROVED | SeasonalExperimentReviewStatus.REJECTED:
                        return True
                return False
            case SeasonalExperimentReviewStatus.APPROVED:
                return next_ == SeasonalExperimentReviewStatus.REJECTED or next_ == SeasonalExperimentReviewStatus.WITHDRAWN
            case SeasonalExperimentReviewStatus.REJECTED:
                return next_ == SeasonalExperimentReviewStatus.WITHDRAWN
        return False

    def move_to(self, next_: SeasonalExperimentReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"seasonal experiment review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def projected_load(self) -> float:
        return round(float(self.batch_size) * self.maximum, 2)

    def copy(self) -> SeasonalExperimentReview:
        return SeasonalExperimentReview(
            code=self.code,
            label=self.label,
            freshness_hours=self.freshness_hours,
            region=self.region,
            batch_size=self.batch_size,
            contact_email=self.contact_email,
            owner_id=self.owner_id,
            version=self.version,
            discount=self.discount,
            maximum=self.maximum,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_seasonal_experiment_review(code: str, label: str) -> SeasonalExperimentReview:
    """Starts a seasonal experiment review in status proposed."""
    return SeasonalExperimentReview(
        code=code,
        label=label,
        freshness_hours=0,
        region="",
        batch_size=0,
        contact_email="",
        owner_id="",
        version=0,
        discount=0.0,
        maximum=0.0,
        status=SeasonalExperimentReviewStatus.PROPOSED,
    )


class SeasonalExperimentReviewRule(Protocol):
    """A rule a seasonal experiment review must pass. Check returns its problems, or none."""

    def check(self, item: SeasonalExperimentReview) -> list[str]: ...


@dataclass
class SeasonalExperimentReviewRequiredRegionRule:
    message: str

    def check(self, item: SeasonalExperimentReview) -> list[str]:
        if item.region.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalExperimentReviewVersionRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalExperimentReview) -> list[str]:
        value = item.version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"version {value} is above {self.max}")
        return problems


@dataclass
class SeasonalExperimentReviewBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: SeasonalExperimentReview) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class SeasonalExperimentReviewCodeLengthRule:
    max_length: int

    def check(self, item: SeasonalExperimentReview) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class SeasonalExperimentReviewRequiredCodeRule:
    message: str

    def check(self, item: SeasonalExperimentReview) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class SeasonalExperimentReviewValidator:
    """Runs every rule of a seasonal experiment review."""

    rules: list[SeasonalExperimentReviewRule]

    def validate(self, item: SeasonalExperimentReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: SeasonalExperimentReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[SeasonalExperimentReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_seasonal_experiment_review_validator() -> SeasonalExperimentReviewValidator:
    return SeasonalExperimentReviewValidator(
        rules=[SeasonalExperimentReviewRequiredRegionRule(message="seasonal experiment review needs an entry"), SeasonalExperimentReviewVersionRangeRule(min=32, max=64), SeasonalExperimentReviewBatchSizeRangeRule(min=80, max=1000), SeasonalExperimentReviewCodeLengthRule(max_length=255), SeasonalExperimentReviewRequiredCodeRule(message="seasonal experiment review needs this field")],
    )


class SeasonalExperimentReviewStore(Protocol):
    """Keeps seasonal experiment reviews by code."""

    def find(self, code: str) -> SeasonalExperimentReview | None: ...

    def save(self, item: SeasonalExperimentReview) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[SeasonalExperimentReview]: ...


@dataclass
class MemorySeasonalExperimentReviewStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, SeasonalExperimentReview]
    order: list[str]

    def find(self, code: str) -> SeasonalExperimentReview | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: SeasonalExperimentReview) -> None:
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

    def list(self) -> list[SeasonalExperimentReview]:
        out: list[SeasonalExperimentReview] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_seasonal_experiment_review_store() -> SeasonalExperimentReviewStore:
    return MemorySeasonalExperimentReviewStore(items={}, order=[])


@dataclass
class CachedSeasonalExperimentReviewStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemorySeasonalExperimentReviewStore
    entries: dict[str, SeasonalExperimentReview]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> SeasonalExperimentReview | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> SeasonalExperimentReview | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: SeasonalExperimentReview) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[SeasonalExperimentReview]:
        return self.inner.list()


def new_cached_seasonal_experiment_review_store(
    inner: MemorySeasonalExperimentReviewStore,
    ttl: int,
    clock: Clock,
) -> SeasonalExperimentReviewStore:
    return CachedSeasonalExperimentReviewStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class SeasonalExperimentReviewQuery:
    """Selects seasonal experiment reviews. Empty fields match all."""

    region: str
    min_freshness_hours: int
    statuses: list[str]
    limit: int

    def matches(self, item: SeasonalExperimentReview) -> bool:
        if self.region != "" and normalize(item.region) != normalize(self.region):
            return False
        if item.freshness_hours < self.min_freshness_hours:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[SeasonalExperimentReview]) -> list[SeasonalExperimentReview]:
        matched: list[SeasonalExperimentReview] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_seasonal_experiment_reviews(
    store: SeasonalExperimentReviewStore,
    query: SeasonalExperimentReviewQuery,
) -> list[SeasonalExperimentReview]:
    return query.apply(store.list())


@dataclass
class SeasonalExperimentReviewView:
    """How screens and exports show a seasonal experiment review."""

    code: str
    label_text: str
    freshness_hours: str
    region: str
    batch_size_text: str
    contact_email: str
    owner_id: str
    version: str
    discount_text: str
    maximum: str
    status_label: str


def to_seasonal_experiment_review_view(item: SeasonalExperimentReview) -> SeasonalExperimentReviewView:
    return SeasonalExperimentReviewView(
        code=item.code,
        label_text=item.label,
        freshness_hours=str(item.freshness_hours),
        region=truncate(item.region, 64),
        batch_size_text=str(item.batch_size),
        contact_email=item.contact_email,
        owner_id=item.owner_id,
        version=str(item.version),
        discount_text=format(item.discount, ".2f"),
        maximum=format(item.maximum, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_seasonal_experiment_review_views(
    items: list[SeasonalExperimentReview],
) -> list[SeasonalExperimentReviewView]:
    views: list[SeasonalExperimentReviewView] = []
    for item in items:
        views.append(to_seasonal_experiment_review_view(item))
    return views


def sum_seasonal_experiment_review_view(view: SeasonalExperimentReviewView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_batch_size = int(view.batch_size_text)
    parsed_version = int(view.version)
    return float(parsed_freshness_hours) + float(parsed_batch_size) + float(parsed_version)


@dataclass
class SeasonalExperimentReviewReport:
    """Totals of seasonal experiment reviews by region."""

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


def build_seasonal_experiment_review_report(
    title: str,
    items: list[SeasonalExperimentReview],
    clock: Clock,
) -> SeasonalExperimentReviewReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return SeasonalExperimentReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


@dataclass
class SeasonalExperimentReviewDesk:
    """Moves seasonal experiment reviews through their life cycle and keeps a journal of what it did."""

    store: SeasonalExperimentReviewStore
    validator: SeasonalExperimentReviewValidator
    clock: Clock
    journal: list[str]

    def _note(self, message: str) -> None:
        self.journal.append(f"{self.clock.now()} {message}")

    def open(self, code: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal experiment review {code} not found")
        self.validator.require_valid(item)
        item.move_to(SeasonalExperimentReviewStatus.APPROVED)
        self.store.save(item)
        self._note(f"{code} is approved")

    def close(self, code: str, reason: str) -> None:
        item = self.store.find(code)
        if item is None:
            raise ValueError(f"seasonal experiment review {code} not found")
        if item.is_terminal():
            self._note(f"{code} already closed")
            return
        item.move_to(SeasonalExperimentReviewStatus.WITHDRAWN)
        self.store.save(item)
        self._note(f"{code} is withdrawn: {reason}")

    def review_stale(self, cutoff: int) -> int:
        changed = 0
        for item in self.store.list():
            if item.is_terminal():
                continue
            problems = self.validator.validate(item)
            if len(problems) == 0:
                continue
            self._note(f"{item.code} needs attention: {', '.join(problems)}")
            changed += 1
        return changed


def new_seasonal_experiment_review_desk(
    store: SeasonalExperimentReviewStore,
    clock: Clock,
) -> SeasonalExperimentReviewDesk:
    return SeasonalExperimentReviewDesk(
        store=store,
        validator=default_seasonal_experiment_review_validator(),
        clock=clock,
        journal=[],
    )


def seasonal_experiment_review_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def normalize_seasonal_experiment_review_code(code: str) -> str:
    """Puts a seasonal experiment review code in its canonical SER- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SER-"):
        return clean
    return f"SER-{clean.replace(' ', '-')}"


def merge_seasonal_experiment_review_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
