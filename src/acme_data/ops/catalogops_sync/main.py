"""Command catalogops-sync syncs catalogops's records between the services that hold them."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os

import grpc

from acme_data.ops.catalogops_sync.sync_notebook_number import sync_notebook_number
from acme_data.ops.catalogops_sync.hand_off_model_versions_timezone import hand_off_model_versions_timezone
from acme_data.ops.catalogops_sync.mirror_demand_forecast_id import mirror_demand_forecast_id
from acme_data.ops.catalogops_sync.replay_get_job_openings_message import replay_get_job_openings_message
from acme_data.ops.catalogops_sync.export_data_share_source_id import export_data_share_source_id
from acme_data.ops.catalogops_sync.backfill_video_visit_message import backfill_video_visit_message
from acme_data.ops.catalogops_sync.push_notebook_message import push_notebook_message
from acme_data.ops.catalogops_sync.mirror_loyalty_members_id import mirror_loyalty_members_id
from acme_data.ops.catalogops_sync.replay_feature_view_sync_state_id import replay_feature_view_sync_state_id
from acme_data.ops.catalogops_sync.route_preferences_id import route_preferences_id
from acme_data.ops.catalogops_sync.carry_data_share_totals_message import carry_data_share_totals_message
from acme_data.ops.catalogops_sync.replay_anomaly_message import replay_anomaly_message
from acme_data.ops.catalogops_sync.copy_recommendation_set_approval_status_number import (
    copy_recommendation_set_approval_status_number,
)
from acme_data.ops.catalogops_sync.route_broadcasts_id import route_broadcasts_id
from acme_data.ops.catalogops_sync.export_checkout_session_message import export_checkout_session_message
from acme_data.ops.catalogops_sync.backfill_pipeline_run_status import backfill_pipeline_run_status
from acme_data.ops.catalogops_sync.backfill_venues_message import backfill_venues_message
from acme_data.ops.catalogops_sync.replay_appointments_status import replay_appointments_status
from acme_data.ops.catalogops_sync.sync_work_order_options_message import sync_work_order_options_message
from acme_data.ops.catalogops_sync.settle_yards_id import settle_yards_id
from acme_data.ops.catalogops_sync.replay_loan_applications_token import replay_loan_applications_token
from acme_data.ops.catalogops_sync.settle_annotation_message import settle_annotation_message
from acme_data.ops.catalogops_sync.relay_forecast_model_status import relay_forecast_model_status
from acme_data.ops.catalogops_sync.sync_patients_token import sync_patients_token
from acme_data.ops.catalogops_sync.mirror_venues_message import mirror_venues_message
from acme_data.ops.catalogops_sync.copy_dashboard_message import copy_dashboard_message
from acme_data.ops.catalogops_sync.route_bank_account_message import route_bank_account_message
from acme_data.ops.catalogops_sync.push_access_policy_status import push_access_policy_status

log = logging.getLogger(__name__)


async def run(mesh: str, tenant: str) -> int:
    """Runs every job of the program once and returns how many failed."""
    failed = 0
    log.info("catalogops-sync starts for %s", tenant)
    async with grpc.aio.insecure_channel(mesh) as channel:
        try:
            await sync_notebook_number(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("sync notebook number failed: %s", error)
            failed += 1
        try:
            await hand_off_model_versions_timezone(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("hand off model versions timezone failed: %s", error)
            failed += 1
        try:
            await mirror_demand_forecast_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("mirror demand forecast id failed: %s", error)
            failed += 1
        try:
            await replay_get_job_openings_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("replay get job openings message failed: %s", error)
            failed += 1
        try:
            await export_data_share_source_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("export data share source id failed: %s", error)
            failed += 1
        try:
            await backfill_video_visit_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("backfill video visit message failed: %s", error)
            failed += 1
        try:
            await push_notebook_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("push notebook message failed: %s", error)
            failed += 1
        try:
            await mirror_loyalty_members_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("mirror loyalty members id failed: %s", error)
            failed += 1
        try:
            await replay_feature_view_sync_state_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("replay feature view sync state id failed: %s", error)
            failed += 1
        try:
            await route_preferences_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("route preferences id failed: %s", error)
            failed += 1
        try:
            await carry_data_share_totals_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("carry data share totals message failed: %s", error)
            failed += 1
        try:
            await replay_anomaly_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("replay anomaly message failed: %s", error)
            failed += 1
        try:
            await copy_recommendation_set_approval_status_number(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("copy recommendation set approval status number failed: %s", error)
            failed += 1
        try:
            await route_broadcasts_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("route broadcasts id failed: %s", error)
            failed += 1
        try:
            await export_checkout_session_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("export checkout session message failed: %s", error)
            failed += 1
        try:
            await backfill_pipeline_run_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("backfill pipeline run status failed: %s", error)
            failed += 1
        try:
            await backfill_venues_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("backfill venues message failed: %s", error)
            failed += 1
        try:
            await replay_appointments_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("replay appointments status failed: %s", error)
            failed += 1
        try:
            await sync_work_order_options_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("sync work order options message failed: %s", error)
            failed += 1
        try:
            await settle_yards_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("settle yards id failed: %s", error)
            failed += 1
        try:
            await replay_loan_applications_token(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("replay loan applications token failed: %s", error)
            failed += 1
        try:
            await settle_annotation_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("settle annotation message failed: %s", error)
            failed += 1
        try:
            await relay_forecast_model_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("relay forecast model status failed: %s", error)
            failed += 1
        try:
            await sync_patients_token(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("sync patients token failed: %s", error)
            failed += 1
        try:
            await mirror_venues_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("mirror venues message failed: %s", error)
            failed += 1
        try:
            await copy_dashboard_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("copy dashboard message failed: %s", error)
            failed += 1
        try:
            await route_bank_account_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("route bank account message failed: %s", error)
            failed += 1
        try:
            await push_access_policy_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("push access policy status failed: %s", error)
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
