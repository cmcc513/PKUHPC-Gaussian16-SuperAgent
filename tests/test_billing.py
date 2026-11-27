"""机时费估算、余额台账与计算偏好。"""

from __future__ import annotations

import pytest

from pkuhpc_g16 import billing
from pkuhpc_g16.agent.tools import AgentContext, ToolRegistry
from pkuhpc_g16.credentials import MemoryCredentialStore
from pkuhpc_g16.settings import AppSettings


def test_tariff_matches_published_price_list():
    wm2_standard = billing.rate_for("pku-wm2", "C064M0256G", "normal")
    assert wm2_standard[0] is not None and wm2_standard[1] is True
    assert wm2_standard[0].prices == {"low": 0.035, "normal": 0.05, "high": 0.07}
    wm2_fat = billing.rate_for("pku-wm2", "C064M1024G", "high")[0]
    assert wm2_fat.node_type == "fat" and wm2_fat.prices["high"] == 0.10
    wm1_fat = billing.rate_for("pku-wm1", "C144M4096G", "low")[0]
    assert wm1_fat.cores_per_node == 144 and wm1_fat.mem_gb == 4096


def test_cost_uses_cores_times_hours_times_price():
    # 8 cores × 1 hour × 0.05 (wm2 ordinary node, normal QOS) = 0.40
    estimate = billing.estimate_cost(
        "pku-wm2",
        partition="C064M0256G",
        qos="normal",
        nproc=8,
        mem="16GB",
        seconds=3600,
    )
    assert estimate.billing_cores == 8
    assert estimate.unit_price == 0.05
    assert estimate.cost == pytest.approx(0.40)
    assert estimate.approximate is False


def test_memory_ratio_can_raise_the_billed_core_count():
    # wm2 fat node: 1024 GB / 64 cores = 16 GB per core; 200 GB needs 13 cores.
    estimate = billing.estimate_cost(
        "pku-wm2",
        partition="C064M1024G",
        qos="low",
        nproc=4,
        mem="200GB",
        seconds=1800,
    )
    assert estimate.billing_cores == 13
    assert estimate.cost == pytest.approx(13 * 0.5 * 0.05, abs=0.01)
    assert "13 核" in estimate.note


def test_unknown_partition_and_qos_fall_back_with_a_note():
    estimate = billing.estimate_cost(
        "pku-wm2", partition="cpu", qos="turbo", nproc=4, mem="8GB", seconds=3600
    )
    assert estimate.cost > 0
    assert estimate.approximate is True
    assert "C064M0256G" in estimate.note and "normal" in estimate.note


def test_cluster_without_published_tariff_is_not_billed():
    estimate = billing.estimate_cost("virtual", partition="cpu", nproc=4, mem="8GB", seconds=3600)
    assert estimate.cost == 0.0
    assert "没有公开" in estimate.note


def test_elapsed_and_memory_parsing():
    assert billing.parse_elapsed_seconds("00:00:12") == 12
    assert billing.parse_elapsed_seconds("1:00:00") == 3600
    assert billing.parse_elapsed_seconds("2-01:02:03") == 2 * 86400 + 3723
    assert billing.parse_elapsed_seconds("59") == 59
    assert billing.parse_elapsed_seconds("") == 0
    assert billing.gaussian_mem_gb("16GB") == 16
    assert billing.gaussian_mem_gb("12800M") == pytest.approx(12.5)
    assert billing.gaussian_mem_gb("4MW") == pytest.approx(0.03125)


def test_quota_lifecycle_and_alerts():
    settings = AppSettings()
    settings.save = lambda *a, **k: None  # type: ignore[assignment]
    account = billing.set_limit(settings, "pku-wm2", "demo", 100.0, alert_below=20.0)
    assert account["limit"] == 100.0 and billing.remaining(account) == 100.0
    assert billing.low_balance_alerts(settings) == []

    estimate = billing.estimate_cost(
        "pku-wm2", partition="C064M0256G", qos="normal", nproc=16, mem="32GB", seconds=3600
    )
    assert billing.record_run_cost(
        settings,
        run_id="run_1",
        cluster_id="pku-wm2",
        username="demo",
        name="water opt",
        project="demo",
        estimate=estimate,
    )
    # Recording again (e.g. another poll) must not double-charge.
    assert not billing.record_run_cost(
        settings,
        run_id="run_1",
        cluster_id="pku-wm2",
        username="demo",
        name="water opt",
        project="demo",
        estimate=estimate,
    )
    report = billing.account_report(settings, "pku-wm2", "demo")
    assert report["spent"] == pytest.approx(estimate.cost)
    assert report["remaining"] == pytest.approx(100.0 - estimate.cost)
    assert report["entries"][0]["run_id"] == "run_1"

    # Push the balance below the threshold and expect one alert.
    billing.set_limit(settings, "pku-wm2", "demo", 1.0, alert_below=5.0)
    alerts = billing.low_balance_alerts(settings)
    assert len(alerts) == 1 and alerts[0]["cluster_id"] == "pku-wm2"
    assert alerts[0]["remaining"] == pytest.approx(1.0 - estimate.cost)

    billing.reset_spent(settings, "pku-wm2", "demo")
    assert billing.account_report(settings, "pku-wm2", "demo")["spent"] == 0.0
    # 阈值高于限额时仍会提醒（提醒值要设得比限额小才有意义）。
    billing.set_limit(settings, "pku-wm2", "demo", 1.0, alert_below=0.5)
    assert billing.low_balance_alerts(settings) == []

    billing.cancel_limit(settings, "pku-wm2", "demo")
    assert billing.account_report(settings, "pku-wm2", "demo")["has_limit"] is False


def test_settings_round_trip_keeps_preference_and_ledger():
    settings = AppSettings()
    settings.compute_preference.max_nproc = 16
    settings.compute_preference.node_type = "fat"
    settings.compute_preference.qos = "normal"
    billing.set_limit(settings, "pku-wm2", "demo", 50.0, alert_below=10.0)
    restored = AppSettings.from_dict(settings.to_dict())
    assert restored.compute_preference.max_nproc == 16
    assert restored.compute_preference.node_type == "fat"
    assert restored.compute_preference.qos == "normal"
    assert restored.billing_accounts["pku-wm2:demo"]["limit"] == 50.0


def test_apply_preference_caps_cores_and_picks_the_node_partition():
    settings = AppSettings()
    settings.compute_preference.max_nproc = 16
    settings.compute_preference.node_type = "fat"
    settings.compute_preference.qos = "low"
    resolved = billing.apply_preference(settings, "pku-wm2", nproc=32)
    assert resolved["nproc"] == 16
    assert resolved["partition"] == "C064M1024G"
    assert resolved["qos"] == "low"
    assert any("16" in note for note in resolved["notes"])
    # A user who explicitly asks for more cores can bypass the cap.
    bypass = billing.apply_preference(settings, "pku-wm2", nproc=32, respect=False)
    assert bypass["nproc"] == 32
    # A cluster without fat nodes keeps the caller's partition.
    wmsk = billing.apply_preference(settings, "pku-wmsk1", nproc=8, partition="C032M0128G")
    assert wmsk["partition"] == "C032M0128G"


def test_default_cluster_is_weiming2():
    settings = AppSettings()
    assert settings.last_cluster_id == "pku-wm2"
    cluster = settings.cluster(settings.last_cluster_id)
    assert cluster.name == "未名二号" and cluster.default_partition == "C064M0256G"


async def test_create_plan_applies_preference_and_reports_it(hpc, water_xyz):
    hpc.settings.compute_preference.max_nproc = 4
    hpc.settings.compute_preference.qos = "normal"
    conversation = hpc.store.create_conversation("偏好")
    registry = ToolRegistry(
        AgentContext(hpc.service, hpc.settings, MemoryCredentialStore(), conversation.id, "demo")
    )
    added = await registry.execute("add_structure", {"name": "water", "xyz_text": water_xyz})
    created = await registry.execute(
        "create_plan",
        {
            "name": "pref sp",
            "structure_id": added.data["structure_id"],
            "task_kind": "single_point",
            "nproc": 16,
        },
    )
    assert created.ok
    plan = hpc.service.store.get_plan(created.data["plan_id"])
    assert plan.resources.nproc == 4
    assert plan.resources.qos == "normal"
    assert "计算偏好" in created.content
    bypass = await registry.execute(
        "create_plan",
        {
            "name": "pref bypass",
            "structure_id": added.data["structure_id"],
            "task_kind": "single_point",
            "nproc": 16,
            "ignore_preference": True,
        },
    )
    assert hpc.service.store.get_plan(bypass.data["plan_id"]).resources.nproc == 16


async def test_compute_preferences_tool_round_trip(hpc):
    conversation = hpc.store.create_conversation("偏好工具")
    registry = ToolRegistry(
        AgentContext(hpc.service, hpc.settings, MemoryCredentialStore(), conversation.id, "demo")
    )
    updated = await registry.execute(
        "compute_preferences", {"max_nproc": 24, "node_type": "fat", "qos": "high"}
    )
    assert updated.ok and updated.data["changed"] is True
    assert hpc.settings.compute_preference.max_nproc == 24
    assert updated.data["partition"] == billing.partition_for(hpc.settings.last_cluster_id, "fat")
    queried = await registry.execute("compute_preferences", {})
    assert queried.data["changed"] is False
    assert "24" in queried.content


async def test_billing_status_tool_sets_and_clears_limit(hpc):
    hpc.settings.save = lambda *a, **k: None  # type: ignore[assignment]
    conversation = hpc.store.create_conversation("机时费")
    registry = ToolRegistry(
        AgentContext(hpc.service, hpc.settings, MemoryCredentialStore(), conversation.id, "demo")
    )
    saved = await registry.execute(
        "billing_status", {"set_limit": 88.0, "alert_below": 12.0}
    )
    assert saved.ok
    report = saved.data["report"]
    assert report["limit"] == 88.0 and report["remaining"] == 88.0
    assert "余额 88.00 元" in saved.content
    cleared = await registry.execute("billing_status", {"clear_limit": True})
    assert cleared.data["report"]["has_limit"] is False


async def test_qos_reaches_the_job_script(hpc, water_xyz):
    """The preferred QOS must end up as #SBATCH --qos in run.sbatch."""
    from pkuhpc_g16.domain.models import GaussianOptions, ResourceRequest, TaskKind
    from pkuhpc_g16.gaussian.gjf import parse_structure

    parsed = parse_structure(water_xyz, "water")
    structure = hpc.service.add_structure(
        parsed.name,
        parsed.source_format,
        parsed.source_text,
        parsed.atoms,
        parsed.charge,
        parsed.multiplicity,
    )
    plan = hpc.service.create_plan(
        name="qos plan",
        structure_id=structure.id,
        options=GaussianOptions(task_kind=TaskKind.SINGLE_POINT, nproc=4, mem="4GB"),
        resources=ResourceRequest(
            nproc=4, mem="4G", walltime="00:30:00", partition="C064M1024G", qos="high"
        ),
        cluster_id="pku-wm2",
        username="demo",
    )
    preview = hpc.service.preview(plan.id)
    assert "#SBATCH --qos=high" in preview.script_text
    assert preview.ok, [i.message for i in preview.issues]


async def test_update_plan_tool_sets_qos(hpc, water_xyz):
    conversation = hpc.store.create_conversation("qos")
    registry = ToolRegistry(
        AgentContext(hpc.service, hpc.settings, MemoryCredentialStore(), conversation.id, "demo")
    )
    added = await registry.execute("add_structure", {"name": "water", "xyz_text": water_xyz})
    created = await registry.execute(
        "create_plan",
        {
            "name": "qos sp",
            "structure_id": added.data["structure_id"],
            "task_kind": "single_point",
        },
    )
    updated = await registry.execute(
        "update_plan", {"plan_id": created.data["plan_id"], "qos": "low"}
    )
    assert updated.ok
    assert hpc.service.store.get_plan(updated.data["plan_id"]).resources.qos == "low"


async def test_completed_run_records_cost_once(hpc, water_xyz):
    """A finished run is billed from the scheduler runtime, exactly once."""
    from conftest import complete_run
    from pkuhpc_g16.domain.models import GaussianOptions, ResourceRequest, TaskKind

    hpc.settings.save = lambda *a, **k: None  # type: ignore[assignment]
    billing.set_limit(hpc.settings, "pku-wm1", "demo", 500.0, alert_below=10.0)
    service = hpc.service
    from pkuhpc_g16.gaussian.gjf import parse_structure

    parsed = parse_structure(water_xyz, "water")
    record = service.add_structure(
        parsed.name,
        parsed.source_format,
        parsed.source_text,
        parsed.atoms,
        parsed.charge,
        parsed.multiplicity,
    )
    plan = service.create_plan(
        name="billing sp",
        structure_id=record.id,
        options=GaussianOptions(task_kind=TaskKind.SINGLE_POINT, nproc=4, mem="4GB"),
        resources=ResourceRequest(
            nproc=4, mem="4G", walltime="00:30:00", partition="C032M0128G", qos="normal"
        ),
        cluster_id="pku-wm1",
        username="demo",
    )
    preview = service.preview(plan.id)
    service.approve(plan.id, preview.snapshot_hash)
    run = await service.submit(plan.id, preview.snapshot_hash)
    assert run.nproc == 4 and run.partition == "C032M0128G" and run.qos == "normal"
    run = await complete_run(service, run)
    assert run.elapsed
    entries = [e for e in hpc.settings.billing_entries if e["run_id"] == run.id]
    assert len(entries) == 1
    expected = billing.estimate_cost(
        "pku-wm1",
        partition="C032M0128G",
        qos="normal",
        nproc=4,
        mem="4G",
        seconds=billing.parse_elapsed_seconds(run.elapsed),
    )
    assert entries[0]["cost"] == pytest.approx(expected.cost)
    assert entries[0]["billing_cores"] == 4
    assert entries[0]["qos"] == "normal"
    assert run.cost == pytest.approx(expected.cost)
    # Polling again after completion must not add a second entry.
    await service.refresh(run)
    assert len([e for e in hpc.settings.billing_entries if e["run_id"] == run.id]) == 1
    account = billing.get_account(hpc.settings, "pku-wm1", "demo")
    assert account["spent"] == pytest.approx(entries[0]["cost"])
