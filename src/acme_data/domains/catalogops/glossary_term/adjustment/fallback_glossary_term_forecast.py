"""Fallback glossary term forecasts: the record, its views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize, truncate


class FallbackGlossaryTermForecastStatus(StrEnum):
    """Where a fallback glossary term forecast is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class FallbackGlossaryTermForecast:
    """The record of a fallback glossary term forecast and its current status."""

    code: str
    title: str
    model_id: str
    owner_team: str
    external_ref: str
    column: str
    approved: bool
    schema_version: int
    status: FallbackGlossaryTermForecastStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackGlossaryTermForecastStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: FallbackGlossaryTermForecastStatus) -> bool:
        match self.status:
            case FallbackGlossaryTermForecastStatus.REQUESTED:
                return next_ == FallbackGlossaryTermForecastStatus.GRANTED
            case FallbackGlossaryTermForecastStatus.GRANTED:
                return next_ == FallbackGlossaryTermForecastStatus.REVOKED or next_ == FallbackGlossaryTermForecastStatus.EXPIRED
            case FallbackGlossaryTermForecastStatus.REVOKED:
                match next_:
                    case FallbackGlossaryTermForecastStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackGlossaryTermForecastStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback glossary term forecast {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def measured_value(self) -> float:
        return float(self.schema_version)

    def copy(self) -> FallbackGlossaryTermForecast:
        return FallbackGlossaryTermForecast(
            code=self.code,
            title=self.title,
            model_id=self.model_id,
            owner_team=self.owner_team,
            external_ref=self.external_ref,
            column=self.column,
            approved=self.approved,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_fallback_glossary_term_forecast(code: str, title: str) -> FallbackGlossaryTermForecast:
    """Starts a fallback glossary term forecast in status requested."""
    return FallbackGlossaryTermForecast(
        code=code,
        title=title,
        model_id="",
        owner_team="",
        external_ref="",
        column="",
        approved=False,
        schema_version=0,
        status=FallbackGlossaryTermForecastStatus.REQUESTED,
    )


@dataclass
class FallbackGlossaryTermForecastView:
    """How screens and exports show a fallback glossary term forecast."""

    code: str
    title: str
    model_id: str
    owner_team_text: str
    external_ref: str
    column: str
    approved: str
    schema_version: str
    status_label: str


def to_fallback_glossary_term_forecast_view(item: FallbackGlossaryTermForecast) -> FallbackGlossaryTermForecastView:
    return FallbackGlossaryTermForecastView(
        code=truncate(item.code, 120),
        title=item.title,
        model_id=item.model_id,
        owner_team_text=item.owner_team,
        external_ref=truncate(item.external_ref, 120),
        column=item.column,
        approved=f"{item.approved}",
        schema_version=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_glossary_term_forecast_views(
    items: list[FallbackGlossaryTermForecast],
) -> list[FallbackGlossaryTermForecastView]:
    views: list[FallbackGlossaryTermForecastView] = []
    for item in items:
        views.append(to_fallback_glossary_term_forecast_view(item))
    return views


def sum_fallback_glossary_term_forecast_view(view: FallbackGlossaryTermForecastView) -> float:
    parsed_schema_version = int(view.schema_version)
    return float(parsed_schema_version)


def normalize_fallback_glossary_term_forecast_code(code: str) -> str:
    """Puts a fallback glossary term forecast code in its canonical FGTF- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("FGTF-"):
        return clean
    return f"FGTF-{clean.replace(' ', '-')}"


def fallback_glossary_term_forecast_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"
