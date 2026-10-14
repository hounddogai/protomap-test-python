"""Command governance-exporter exporters governance's records between the services that hold them."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os

import grpc

from acme_data.ops.governance_exporter.push_scenarios_id import push_scenarios_id
from acme_data.ops.governance_exporter.hand_off_pipeline_totals_status import hand_off_pipeline_totals_status
from acme_data.ops.governance_exporter.mirror_dashboard_version_status import mirror_dashboard_version_status
from acme_data.ops.governance_exporter.propagate_fulfillments_message import propagate_fulfillments_message
from acme_data.ops.governance_exporter.hand_off_admission_message import hand_off_admission_message
from acme_data.ops.governance_exporter.backfill_lineage_edge_id import backfill_lineage_edge_id
from acme_data.ops.governance_exporter.route_feature_value_source import route_feature_value_source
from acme_data.ops.governance_exporter.forward_demand_forecast_message import forward_demand_forecast_message
from acme_data.ops.governance_exporter.copy_document_rules_id import copy_document_rules_id
from acme_data.ops.governance_exporter.sync_metric_alert_id import sync_metric_alert_id
from acme_data.ops.governance_exporter.backfill_funnel_approval_status import backfill_funnel_approval_status
from acme_data.ops.governance_exporter.sync_products_status import sync_products_status
from acme_data.ops.governance_exporter.relay_pending_lineage_nodes_token import relay_pending_lineage_nodes_token
from acme_data.ops.governance_exporter.carry_certificate_calculation_status import carry_certificate_calculation_status
from acme_data.ops.governance_exporter.backfill_model_version_id import backfill_model_version_id
from acme_data.ops.governance_exporter.forward_household_id import forward_household_id
from acme_data.ops.governance_exporter.sync_entity_report_status import sync_entity_report_status
from acme_data.ops.governance_exporter.route_scenario_id import route_scenario_id

log = logging.getLogger(__name__)


async def run(mesh: str, tenant: str) -> int:
    """Runs every job of the program once and returns how many failed."""
    failed = 0
    log.info("governance-exporter starts for %s", tenant)
    async with grpc.aio.insecure_channel(mesh) as channel:
        try:
            await push_scenarios_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("push scenarios id failed: %s", error)
            failed += 1
        try:
            await hand_off_pipeline_totals_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("hand off pipeline totals status failed: %s", error)
            failed += 1
        try:
            await mirror_dashboard_version_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("mirror dashboard version status failed: %s", error)
            failed += 1
        try:
            await propagate_fulfillments_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("propagate fulfillments message failed: %s", error)
            failed += 1
        try:
            await hand_off_admission_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("hand off admission message failed: %s", error)
            failed += 1
        try:
            await backfill_lineage_edge_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("backfill lineage edge id failed: %s", error)
            failed += 1
        try:
            await route_feature_value_source(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("route feature value source failed: %s", error)
            failed += 1
        try:
            await forward_demand_forecast_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("forward demand forecast message failed: %s", error)
            failed += 1
        try:
            await copy_document_rules_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("copy document rules id failed: %s", error)
            failed += 1
        try:
            await sync_metric_alert_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("sync metric alert id failed: %s", error)
            failed += 1
        try:
            await backfill_funnel_approval_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("backfill funnel approval status failed: %s", error)
            failed += 1
        try:
            await sync_products_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("sync products status failed: %s", error)
            failed += 1
        try:
            await relay_pending_lineage_nodes_token(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("relay pending lineage nodes token failed: %s", error)
            failed += 1
        try:
            await carry_certificate_calculation_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("carry certificate calculation status failed: %s", error)
            failed += 1
        try:
            await backfill_model_version_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("backfill model version id failed: %s", error)
            failed += 1
        try:
            await forward_household_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("forward household id failed: %s", error)
            failed += 1
        try:
            await sync_entity_report_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("sync entity report status failed: %s", error)
            failed += 1
        try:
            await route_scenario_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("route scenario id failed: %s", error)
            failed += 1
    return failed


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mesh", default=os.environ.get("ACME_MESH", "127.0.0.1:15001"))
    parser.add_argument("--tenant", required=True)
    args = parser.parse_args()
    raise SystemExit(1 if asyncio.run(run(args.mesh, args.tenant)) else 0)


if __name__ == "__main__":
    main()
