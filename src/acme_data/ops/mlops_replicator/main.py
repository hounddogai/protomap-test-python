"""Command mlops-replicator replicators mlops's records between the services that hold them."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os

import grpc

from acme_data.ops.mlops_replicator.replay_broadcasts_id import replay_broadcasts_id
from acme_data.ops.mlops_replicator.propagate_fuel_cards_id import propagate_fuel_cards_id
from acme_data.ops.mlops_replicator.export_demand_forecast_id import export_demand_forecast_id
from acme_data.ops.mlops_replicator.settle_feature_views_message import settle_feature_views_message
from acme_data.ops.mlops_replicator.carry_crypto_key_id import carry_crypto_key_id
from acme_data.ops.mlops_replicator.relay_forecast_models_status import relay_forecast_models_status
from acme_data.ops.mlops_replicator.export_notebook_report_status import export_notebook_report_status
from acme_data.ops.mlops_replicator.propagate_driver_id import propagate_driver_id
from acme_data.ops.mlops_replicator.export_demand_forecast_workflow_status import export_demand_forecast_workflow_status
from acme_data.ops.mlops_replicator.hand_off_household_report_message import hand_off_household_report_message
from acme_data.ops.mlops_replicator.sync_venue_code import sync_venue_code
from acme_data.ops.mlops_replicator.backfill_deliveries_message import backfill_deliveries_message
from acme_data.ops.mlops_replicator.mirror_funnel_approval_id import mirror_funnel_approval_id
from acme_data.ops.mlops_replicator.mirror_deployment_conflict_status import mirror_deployment_conflict_status
from acme_data.ops.mlops_replicator.sync_lineage_nodes_token import sync_lineage_nodes_token
from acme_data.ops.mlops_replicator.carry_feature_view_report_code import carry_feature_view_report_code
from acme_data.ops.mlops_replicator.settle_pipeline_report_message import settle_pipeline_report_message
from acme_data.ops.mlops_replicator.copy_pipeline_step_options_id import copy_pipeline_step_options_id
from acme_data.ops.mlops_replicator.settle_deployment_status import settle_deployment_status
from acme_data.ops.mlops_replicator.copy_workspace_workflow_id import copy_workspace_workflow_id
from acme_data.ops.mlops_replicator.sync_pipeline_step_expiry_status import sync_pipeline_step_expiry_status

log = logging.getLogger(__name__)


async def run(mesh: str, tenant: str) -> int:
    """Runs every job of the program once and returns how many failed."""
    failed = 0
    log.info("mlops-replicator starts for %s", tenant)
    async with grpc.aio.insecure_channel(mesh) as channel:
        try:
            await replay_broadcasts_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("replay broadcasts id failed: %s", error)
            failed += 1
        try:
            await propagate_fuel_cards_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("propagate fuel cards id failed: %s", error)
            failed += 1
        try:
            await export_demand_forecast_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("export demand forecast id failed: %s", error)
            failed += 1
        try:
            await settle_feature_views_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("settle feature views message failed: %s", error)
            failed += 1
        try:
            await carry_crypto_key_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("carry crypto key id failed: %s", error)
            failed += 1
        try:
            await relay_forecast_models_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("relay forecast models status failed: %s", error)
            failed += 1
        try:
            await export_notebook_report_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("export notebook report status failed: %s", error)
            failed += 1
        try:
            await propagate_driver_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("propagate driver id failed: %s", error)
            failed += 1
        try:
            await export_demand_forecast_workflow_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("export demand forecast workflow status failed: %s", error)
            failed += 1
        try:
            await hand_off_household_report_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("hand off household report message failed: %s", error)
            failed += 1
        try:
            await sync_venue_code(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("sync venue code failed: %s", error)
            failed += 1
        try:
            await backfill_deliveries_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("backfill deliveries message failed: %s", error)
            failed += 1
        try:
            await mirror_funnel_approval_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("mirror funnel approval id failed: %s", error)
            failed += 1
        try:
            await mirror_deployment_conflict_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("mirror deployment conflict status failed: %s", error)
            failed += 1
        try:
            await sync_lineage_nodes_token(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("sync lineage nodes token failed: %s", error)
            failed += 1
        try:
            await carry_feature_view_report_code(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("carry feature view report code failed: %s", error)
            failed += 1
        try:
            await settle_pipeline_report_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("settle pipeline report message failed: %s", error)
            failed += 1
        try:
            await copy_pipeline_step_options_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("copy pipeline step options id failed: %s", error)
            failed += 1
        try:
            await settle_deployment_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("settle deployment status failed: %s", error)
            failed += 1
        try:
            await copy_workspace_workflow_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("copy workspace workflow id failed: %s", error)
            failed += 1
        try:
            await sync_pipeline_step_expiry_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("sync pipeline step expiry status failed: %s", error)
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
