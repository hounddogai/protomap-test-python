"""Primary purpose drafts: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class PrimaryPurposeDraftStatus(StrEnum):
    """Where a primary purpose draft is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PrimaryPurposeDraft:
    """The record of a primary purpose draft and its current status."""

    code: str
    label: str
    owner_team: str
    model_id: str
    tags: list[str]
    cost: float
    job_id: str
    drift: float
    region: str
    external_ref: str
    status: PrimaryPurposeDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryPurposeDraftStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PrimaryPurposeDraftStatus) -> bool:
        match self.status:
            case PrimaryPurposeDraftStatus.OPEN:
                match next_:
                    case PrimaryPurposeDraftStatus.REOPENED:
                        return True
                return False
            case PrimaryPurposeDraftStatus.IN_REVIEW:
                return next_ == PrimaryPurposeDraftStatus.REOPENED
            case PrimaryPurposeDraftStatus.RESOLVED:
                match next_:
                    case PrimaryPurposeDraftStatus.REOPENED | PrimaryPurposeDraftStatus.ARCHIVED:
                        return True
                return False
            case PrimaryPurposeDraftStatus.REOPENED:
                match next_:
                    case PrimaryPurposeDraftStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryPurposeDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary purpose draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'primary purpose draft'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_value(self) -> float:
        return round(self.cost * self.drift, 2)

    def copy(self) -> PrimaryPurposeDraft:
        return PrimaryPurposeDraft(
            code=self.code,
            label=self.label,
            owner_team=self.owner_team,
            model_id=self.model_id,
            tags=self.tags,
            cost=self.cost,
            job_id=self.job_id,
            drift=self.drift,
            region=self.region,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_primary_purpose_draft(code: str, label: str) -> PrimaryPurposeDraft:
    """Starts a primary purpose draft in status open."""
    return PrimaryPurposeDraft(
        code=code,
        label=label,
        owner_team="",
        model_id="",
        tags=[],
        cost=0.0,
        job_id="",
        drift=0.0,
        region="",
        external_ref="",
        status=PrimaryPurposeDraftStatus.OPEN,
    )


class PrimaryPurposeDraftRule(Protocol):
    """A rule a primary purpose draft must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryPurposeDraft) -> list[str]: ...


@dataclass
class PrimaryPurposeDraftRequiredCodeRule:
    message: str

    def check(self, item: PrimaryPurposeDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryPurposeDraftTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: PrimaryPurposeDraft) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class PrimaryPurposeDraftRequiredModelIdRule:
    message: str

    def check(self, item: PrimaryPurposeDraft) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryPurposeDraftOwnerTeamLengthRule:
    max_length: int

    def check(self, item: PrimaryPurposeDraft) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryPurposeDraftLabelLengthRule:
    max_length: int

    def check(self, item: PrimaryPurposeDraft) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryPurposeDraftRequiredOwnerTeamRule:
    message: str

    def check(self, item: PrimaryPurposeDraft) -> list[str]:
        if item.owner_team.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryPurposeDraftValidator:
    """Runs every rule of a primary purpose draft."""

    rules: list[PrimaryPurposeDraftRule]

    def validate(self, item: PrimaryPurposeDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: PrimaryPurposeDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryPurposeDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_purpose_draft_validator() -> PrimaryPurposeDraftValidator:
    return PrimaryPurposeDraftValidator(
        rules=[PrimaryPurposeDraftRequiredCodeRule(message="primary purpose draft needs a value"), PrimaryPurposeDraftTagsLimitRule(max_count=32, banned=["manual"]), PrimaryPurposeDraftRequiredModelIdRule(message="primary purpose draft needs an entry"), PrimaryPurposeDraftOwnerTeamLengthRule(max_length=255), PrimaryPurposeDraftLabelLengthRule(max_length=16), PrimaryPurposeDraftRequiredOwnerTeamRule(message="primary purpose draft needs an entry")],
    )


class PrimaryPurposeDraftStore(Protocol):
    """Keeps primary purpose drafts by code."""

    def find(self, code: str) -> PrimaryPurposeDraft | None: ...

    def save(self, item: PrimaryPurposeDraft) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[PrimaryPurposeDraft]: ...


@dataclass
class MemoryPrimaryPurposeDraftStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, PrimaryPurposeDraft]
    order: list[str]

    def find(self, code: str) -> PrimaryPurposeDraft | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: PrimaryPurposeDraft) -> None:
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

    def list(self) -> list[PrimaryPurposeDraft]:
        out: list[PrimaryPurposeDraft] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_primary_purpose_draft_store() -> PrimaryPurposeDraftStore:
    return MemoryPrimaryPurposeDraftStore(items={}, order=[])


@dataclass
class CachedPrimaryPurposeDraftStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryPrimaryPurposeDraftStore
    entries: dict[str, PrimaryPurposeDraft]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> PrimaryPurposeDraft | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> PrimaryPurposeDraft | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: PrimaryPurposeDraft) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[PrimaryPurposeDraft]:
        return self.inner.list()


def new_cached_primary_purpose_draft_store(
    inner: MemoryPrimaryPurposeDraftStore,
    ttl: int,
    clock: Clock,
) -> PrimaryPurposeDraftStore:
    return CachedPrimaryPurposeDraftStore(
        inner=inner,
        entries={},
        expires={},
        ttl=ttl,
        clock=clock,
        hits=0,
        misses=0,
    )


@dataclass
class PrimaryPurposeDraftQuery:
    """Selects primary purpose drafts. Empty fields match all."""

    owner_team: str
    min_drift: float
    statuses: list[str]
    limit: int

    def matches(self, item: PrimaryPurposeDraft) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.drift < self.min_drift:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[PrimaryPurposeDraft]) -> list[PrimaryPurposeDraft]:
        matched: list[PrimaryPurposeDraft] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_primary_purpose_drafts(
    store: PrimaryPurposeDraftStore,
    query: PrimaryPurposeDraftQuery,
) -> list[PrimaryPurposeDraft]:
    return query.apply(store.list())


class PrimaryPurposeDraftAdjuster(Protocol):
    """One step of the primary purpose draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryPurposeDraft, value: float) -> float: ...


@dataclass
class MinimumPrimaryPurposeDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryPurposeDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentPrimaryPurposeDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryPurposeDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class OwnerTeamPrimaryPurposeDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: PrimaryPurposeDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedPrimaryPurposeDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryPurposeDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PrimaryPurposeDraftDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: PrimaryPurposeDraft, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class PrimaryPurposeDraftEngine:
    """Runs the primary purpose draft steps in order and keeps a trace of each."""

    steps: list[PrimaryPurposeDraftAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PrimaryPurposeDraft) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[PrimaryPurposeDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_primary_purpose_draft_engine(flags: Registry) -> PrimaryPurposeDraftEngine:
    return PrimaryPurposeDraftEngine(
        steps=[MinimumPrimaryPurposeDraftAdjuster(minimum=5.6), PercentPrimaryPurposeDraftAdjuster(percent=14.6), OwnerTeamPrimaryPurposeDraftAdjuster(factors={"west": 1.35}), FlaggedPrimaryPurposeDraftAdjuster(flags=flags, flag="primary-purpose-draft-seasonal", percent=-4.3), PrimaryPurposeDraftDriftOffsetAdjuster(weight=1.48)],
        trace=[],
        floor=3.7,
        ceiling=95099.7,
    )


@dataclass
class PrimaryPurposeDraftView:
    """How screens and exports show a primary purpose draft."""

    code: str
    label: str
    owner_team: str
    model_id: str
    cost: str
    job_id: str
    drift: str
    region: str
    external_ref_text: str
    status_label: str


def to_primary_purpose_draft_view(item: PrimaryPurposeDraft) -> PrimaryPurposeDraftView:
    return PrimaryPurposeDraftView(
        code=item.code,
        label=item.label,
        owner_team=item.owner_team,
        model_id=truncate(item.model_id, 40),
        cost=format(item.cost, ".2f"),
        job_id=item.job_id,
        drift=format(item.drift, ".2f"),
        region=item.region,
        external_ref_text=item.external_ref,
        status_label=f"{item.status}".upper(),
    )


def to_primary_purpose_draft_views(items: list[PrimaryPurposeDraft]) -> list[PrimaryPurposeDraftView]:
    views: list[PrimaryPurposeDraftView] = []
    for item in items:
        views.append(to_primary_purpose_draft_view(item))
    return views


def sum_primary_purpose_draft_view(view: PrimaryPurposeDraftView) -> float:
    parsed_cost = float(view.cost)
    parsed_drift = float(view.drift)
    return parsed_cost + parsed_drift


@dataclass
class PrimaryPurposeDraftReport:
    """Totals of primary purpose drafts by owner team."""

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


def build_primary_purpose_draft_report(
    title: str,
    items: list[PrimaryPurposeDraft],
    clock: Clock,
) -> PrimaryPurposeDraftReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return PrimaryPurposeDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def primary_purpose_draft_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def probe_primary_purpose_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-purpose-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
