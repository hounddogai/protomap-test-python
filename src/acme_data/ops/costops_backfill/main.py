"""Command costops-backfill backfills costops's records between the services that hold them."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os

import grpc

from acme_data.ops.costops_backfill.route_labeling_task_message import route_labeling_task_message
from acme_data.ops.costops_backfill.settle_checkout_sessions_id import settle_checkout_sessions_id
from acme_data.ops.costops_backfill.replay_supplier_message import replay_supplier_message
from acme_data.ops.costops_backfill.carry_pipeline_runs_token import carry_pipeline_runs_token
from acme_data.ops.costops_backfill.mirror_patient_homes_token import mirror_patient_homes_token
from acme_data.ops.costops_backfill.replay_promotions_token import replay_promotions_token
from acme_data.ops.costops_backfill.mirror_workspace_subject import mirror_workspace_subject
from acme_data.ops.costops_backfill.settle_admission_options_id import settle_admission_options_id
from acme_data.ops.costops_backfill.forward_trips_message import forward_trips_message
from acme_data.ops.costops_backfill.carry_metric_series_watchers_id import carry_metric_series_watchers_id
from acme_data.ops.costops_backfill.route_recommendation_model_status import route_recommendation_model_status
from acme_data.ops.costops_backfill.replay_dataset_versions_status import replay_dataset_versions_status
from acme_data.ops.costops_backfill.backfill_anomaly_feedback_workflows_id import backfill_anomaly_feedback_workflows_id
from acme_data.ops.costops_backfill.relay_pipeline_workflows_token import relay_pipeline_workflows_token
from acme_data.ops.costops_backfill.route_dataset_status import route_dataset_status
from acme_data.ops.costops_backfill.copy_lineage_edge_workflow_id import copy_lineage_edge_workflow_id
from acme_data.ops.costops_backfill.push_metric_series_id import push_metric_series_id
from acme_data.ops.costops_backfill.replay_recommendation_model_workflow_id import (
    replay_recommendation_model_workflow_id,
)
from acme_data.ops.costops_backfill.forward_pipeline_run_message import forward_pipeline_run_message
from acme_data.ops.costops_backfill.carry_show_id import carry_show_id
from acme_data.ops.costops_backfill.sync_annotation_approval_source import sync_annotation_approval_source
from acme_data.ops.costops_backfill.hand_off_feature_view_workflow_id import hand_off_feature_view_workflow_id
from acme_data.ops.costops_backfill.relay_prescriptions_token import relay_prescriptions_token
from acme_data.ops.costops_backfill.forward_crypto_key_id import forward_crypto_key_id

log = logging.getLogger(__name__)


async def run(mesh: str, tenant: str) -> int:
    """Runs every job of the program once and returns how many failed."""
    failed = 0
    log.info("costops-backfill starts for %s", tenant)
    async with grpc.aio.insecure_channel(mesh) as channel:
        try:
            await route_labeling_task_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("route labeling task message failed: %s", error)
            failed += 1
        try:
            await settle_checkout_sessions_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("settle checkout sessions id failed: %s", error)
            failed += 1
        try:
            await replay_supplier_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("replay supplier message failed: %s", error)
            failed += 1
        try:
            await carry_pipeline_runs_token(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("carry pipeline runs token failed: %s", error)
            failed += 1
        try:
            await mirror_patient_homes_token(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("mirror patient homes token failed: %s", error)
            failed += 1
        try:
            await replay_promotions_token(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("replay promotions token failed: %s", error)
            failed += 1
        try:
            await mirror_workspace_subject(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("mirror workspace subject failed: %s", error)
            failed += 1
        try:
            await settle_admission_options_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("settle admission options id failed: %s", error)
            failed += 1
        try:
            await forward_trips_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("forward trips message failed: %s", error)
            failed += 1
        try:
            await carry_metric_series_watchers_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("carry metric series watchers id failed: %s", error)
            failed += 1
        try:
            await route_recommendation_model_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("route recommendation model status failed: %s", error)
            failed += 1
        try:
            await replay_dataset_versions_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("replay dataset versions status failed: %s", error)
            failed += 1
        try:
            await backfill_anomaly_feedback_workflows_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("backfill anomaly feedback workflows id failed: %s", error)
            failed += 1
        try:
            await relay_pipeline_workflows_token(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("relay pipeline workflows token failed: %s", error)
            failed += 1
        try:
            await route_dataset_status(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("route dataset status failed: %s", error)
            failed += 1
        try:
            await copy_lineage_edge_workflow_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("copy lineage edge workflow id failed: %s", error)
            failed += 1
        try:
            await push_metric_series_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("push metric series id failed: %s", error)
            failed += 1
        try:
            await replay_recommendation_model_workflow_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("replay recommendation model workflow id failed: %s", error)
            failed += 1
        try:
            await forward_pipeline_run_message(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("forward pipeline run message failed: %s", error)
            failed += 1
        try:
            await carry_show_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("carry show id failed: %s", error)
            failed += 1
        try:
            await sync_annotation_approval_source(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("sync annotation approval source failed: %s", error)
            failed += 1
        try:
            await hand_off_feature_view_workflow_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("hand off feature view workflow id failed: %s", error)
            failed += 1
        try:
            await relay_prescriptions_token(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("relay prescriptions token failed: %s", error)
            failed += 1
        try:
            await forward_crypto_key_id(channel)
        except (grpc.aio.AioRpcError, LookupError) as error:
            log.error("forward crypto key id failed: %s", error)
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
