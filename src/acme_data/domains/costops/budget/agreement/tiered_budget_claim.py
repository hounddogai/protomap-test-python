"""Tiered budget claims: the record, its validation rules, stores, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import filter_items, sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class TieredBudgetClaimStatus(StrEnum):
    """Where a tiered budget claim is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class TieredBudgetClaim:
    """A tiered budget claim. Its code is unique within a tenant."""

    code: str
    title: str
    limit: int
    feature_name: str
    name: str
    ratio: float
    owner_team: str
    owner_id: str
    archived: bool
    locale: str
    external_ref: str
    status: TieredBudgetClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredBudgetClaimStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: TieredBudgetClaimStatus) -> bool:
        match self.status:
            case TieredBudgetClaimStatus.CREATED:
                match next_:
                    case TieredBudgetClaimStatus.PUBLISHED:
                        return True
                return False
            case TieredBudgetClaimStatus.VALIDATED:
                return next_ == TieredBudgetClaimStatus.PUBLISHED or next_ == TieredBudgetClaimStatus.RETIRED
            case TieredBudgetClaimStatus.PUBLISHED:
                match next_:
                    case TieredBudgetClaimStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: TieredBudgetClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered budget claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def adjusted_total(self) -> float:
        return round(self.ratio - float(self.limit), 2)

    def copy(self) -> TieredBudgetClaim:
        return TieredBudgetClaim(
            code=self.code,
            title=self.title,
            limit=self.limit,
            feature_name=self.feature_name,
            name=self.name,
            ratio=self.ratio,
            owner_team=self.owner_team,
            owner_id=self.owner_id,
            archived=self.archived,
            locale=self.locale,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_tiered_budget_claim(code: str, title: str) -> TieredBudgetClaim:
    """Starts a tiered budget claim in status created."""
    return TieredBudgetClaim(
        code=code,
        title=title,
        limit=0,
        feature_name="",
        name="",
        ratio=0.0,
        owner_team="",
        owner_id="",
        archived=False,
        locale="",
        external_ref="",
        status=TieredBudgetClaimStatus.CREATED,
    )


class TieredBudgetClaimRule(Protocol):
    """A rule a tiered budget claim must pass. Check returns its problems, or none."""

    def check(self, item: TieredBudgetClaim) -> list[str]: ...


@dataclass
class TieredBudgetClaimTitleLengthRule:
    max_length: int

    def check(self, item: TieredBudgetClaim) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredBudgetClaimFeatureNameLengthRule:
    max_length: int

    def check(self, item: TieredBudgetClaim) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredBudgetClaimRequiredNameRule:
    message: str

    def check(self, item: TieredBudgetClaim) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredBudgetClaimRatioRangeRule:
    min: float
    max: float

    def check(self, item: TieredBudgetClaim) -> list[str]:
        value = item.ratio
        problems: list[str] = []
        if value < self.min:
            problems.append(f"ratio {value} is below {self.min}")
        if value > self.max:
            problems.append(f"ratio {value} is above {self.max}")
        return problems


@dataclass
class TieredBudgetClaimValidator:
    """Runs every rule of a tiered budget claim."""

    rules: list[TieredBudgetClaimRule]

    def validate(self, item: TieredBudgetClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredBudgetClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredBudgetClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_budget_claim_validator() -> TieredBudgetClaimValidator:
    return TieredBudgetClaimValidator(
        rules=[TieredBudgetClaimTitleLengthRule(max_length=1000), TieredBudgetClaimFeatureNameLengthRule(max_length=80), TieredBudgetClaimRequiredNameRule(message="tiered budget claim needs this field"), TieredBudgetClaimRatioRangeRule(min=6.4, max=4824.3)],
    )


class TieredBudgetClaimStore(Protocol):
    """Keeps tiered budget claims by code."""

    def find(self, code: str) -> TieredBudgetClaim | None: ...

    def save(self, item: TieredBudgetClaim) -> None: ...

    def remove(self, code: str) -> bool: ...

    def list(self) -> list[TieredBudgetClaim]: ...


@dataclass
class MemoryTieredBudgetClaimStore:
    """Keeps records in memory, in the order they were first saved."""

    items: dict[str, TieredBudgetClaim]
    order: list[str]

    def find(self, code: str) -> TieredBudgetClaim | None:
        found = self.items.get(code)
        if found is None:
            return None
        return found

    def save(self, item: TieredBudgetClaim) -> None:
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

    def list(self) -> list[TieredBudgetClaim]:
        out: list[TieredBudgetClaim] = []
        for key in self.order:
            found = self.items.get(key)
            if found is None:
                continue
            out.append(found)
        return out


def new_memory_tiered_budget_claim_store() -> TieredBudgetClaimStore:
    return MemoryTieredBudgetClaimStore(items={}, order=[])


@dataclass
class CachedTieredBudgetClaimStore:
    """Serves reads from a short-lived cache in front of another store."""

    inner: MemoryTieredBudgetClaimStore
    entries: dict[str, TieredBudgetClaim]
    expires: dict[str, int]
    ttl: int
    clock: Clock
    hits: int
    misses: int

    def _load(self, code: str) -> TieredBudgetClaim | None:
        """Reads a record from the inner store and keeps it until it expires."""
        self.misses += 1
        found = self.inner.find(code)
        if found is None:
            return None
        self.entries[code] = found
        self.expires[code] = self.clock.now() + self.ttl
        return found

    def find(self, code: str) -> TieredBudgetClaim | None:
        hit = self.entries.get(code)
        if hit is None:
            return self._load(code)
        if self.clock.now() > self.expires.get(code, 0):
            return self._load(code)
        self.hits += 1
        return hit

    def save(self, item: TieredBudgetClaim) -> None:
        self.inner.save(item)
        self.entries[item.code] = item
        self.expires[item.code] = self.clock.now() + self.ttl

    def remove(self, code: str) -> bool:
        self.entries.pop(code, None)
        self.expires.pop(code, None)
        return self.inner.remove(code)

    def list(self) -> list[TieredBudgetClaim]:
        return self.inner.list()


def new_cached_tiered_budget_claim_store(
    inner: MemoryTieredBudgetClaimStore,
    ttl: int,
    clock: Clock,
) -> TieredBudgetClaimStore:
    return CachedTieredBudgetClaimStore(inner=inner, entries={}, expires={}, ttl=ttl, clock=clock, hits=0, misses=0)


@dataclass
class TieredBudgetClaimQuery:
    """Selects tiered budget claims. Empty fields match all."""

    owner_team: str
    min_ratio: float
    statuses: list[str]
    limit: int

    def matches(self, item: TieredBudgetClaim) -> bool:
        if self.owner_team != "" and normalize(item.owner_team) != normalize(self.owner_team):
            return False
        if item.ratio < self.min_ratio:
            return False
        if len(self.statuses) > 0 and not f"{item.status}" in self.statuses:
            return False
        return True

    def apply(self, items: list[TieredBudgetClaim]) -> list[TieredBudgetClaim]:
        matched: list[TieredBudgetClaim] = filter_items(items, lambda candidate: self.matches(candidate))
        if self.limit > 0 and len(matched) > self.limit:
            return take(matched, self.limit)
        return matched


def find_tiered_budget_claims(
    store: TieredBudgetClaimStore,
    query: TieredBudgetClaimQuery,
) -> list[TieredBudgetClaim]:
    return query.apply(store.list())


class TieredBudgetClaimAdjuster(Protocol):
    """One step of the tiered budget claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredBudgetClaim, value: float) -> float: ...


@dataclass
class RoundingTieredBudgetClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: TieredBudgetClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedTieredBudgetClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: TieredBudgetClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapTieredBudgetClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredBudgetClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class OwnerTeamTieredBudgetClaimAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by owner team"

    def adjust(self, item: TieredBudgetClaim, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumTieredBudgetClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: TieredBudgetClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredTieredBudgetClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: TieredBudgetClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class TieredBudgetClaimEngine:
    """Runs the tiered budget claim steps in order and keeps a trace of each."""

    steps: list[TieredBudgetClaimAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: TieredBudgetClaim) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[TieredBudgetClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_tiered_budget_claim_engine(flags: Registry) -> TieredBudgetClaimEngine:
    return TieredBudgetClaimEngine(
        steps=[RoundingTieredBudgetClaimAdjuster(step=5.0), FlaggedTieredBudgetClaimAdjuster(flags=flags, flag="tiered-budget-claim-lenient", percent=-6.3), CapTieredBudgetClaimAdjuster(cap=9194.0), OwnerTeamTieredBudgetClaimAdjuster(factors={"north": 1.24, "south": 1.38}), MinimumTieredBudgetClaimAdjuster(minimum=33.8), TieredTieredBudgetClaimAdjuster(bounds=[4733.0, 8992.0], rates=[1.09, 1.09])],
        trace=[],
        floor=2.4,
        ceiling=27095.1,
    )


@dataclass
class TieredBudgetClaimView:
    """How screens and exports show a tiered budget claim."""

    code: str
    title_text: str
    limit_text: str
    feature_name: str
    name: str
    ratio_text: str
    owner_team_text: str
    owner_id_text: str
    archived_text: str
    locale_text: str
    external_ref_text: str
    status_label: str


def to_tiered_budget_claim_view(item: TieredBudgetClaim) -> TieredBudgetClaimView:
    return TieredBudgetClaimView(
        code=truncate(item.code, 120),
        title_text=item.title,
        limit_text=str(item.limit),
        feature_name=item.feature_name,
        name=item.name,
        ratio_text=format(item.ratio, ".2f"),
        owner_team_text=item.owner_team,
        owner_id_text=truncate(item.owner_id, 40),
        archived_text=f"{item.archived}",
        locale_text=item.locale,
        external_ref_text=item.external_ref,
        status_label=f"{item.status}".upper(),
    )


def to_tiered_budget_claim_views(items: list[TieredBudgetClaim]) -> list[TieredBudgetClaimView]:
    views: list[TieredBudgetClaimView] = []
    for item in items:
        views.append(to_tiered_budget_claim_view(item))
    return views


def sum_tiered_budget_claim_view(view: TieredBudgetClaimView) -> float:
    parsed_limit = int(view.limit_text)
    parsed_ratio = float(view.ratio_text)
    return float(parsed_limit) + parsed_ratio


@dataclass
class TieredBudgetClaimReport:
    """Totals of tiered budget claims by owner team."""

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


def build_tiered_budget_claim_report(
    title: str,
    items: list[TieredBudgetClaim],
    clock: Clock,
) -> TieredBudgetClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return TieredBudgetClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def tiered_budget_claim_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def tiered_budget_claim_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def tiered_budget_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 56759.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 56759.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_tiered_budget_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
