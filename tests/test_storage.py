"""Project database behaviour."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from pkuhpc_g16.domain.models import GaussianOptions, PlanRevision, ResourceRequest, TaskKind
from pkuhpc_g16.storage.project_store import ProjectStore


def test_project_roundtrip_and_messages(tmp_path: Path):
    store = ProjectStore.create(tmp_path / "demo", "示例项目", "说明")
    store._set_meta("remote_workspace", "~/pkuhpc")
    store.close()

    reopened = ProjectStore.open(tmp_path / "demo")
    assert reopened.project.name == "示例项目"
    assert reopened.project.description == "说明"

    structure = reopened.add_structure(
        "water", "xyz", "3\nwater\nO 0 0 0\nH 0 1 0\nH 0 -1 0\n", [], charge=0, multiplicity=1
    )
    plan = PlanRevision(
        id="plan_1",
        project_id=reopened.project.id,
        name="water sp",
        revision=1,
        structure_id=structure.id,
        options=GaussianOptions(task_kind=TaskKind.SINGLE_POINT),
        resources=ResourceRequest(nproc=2, mem="4G", walltime="00:10:00"),
    )
    reopened.add_plan(plan)
    task = reopened.add_task(plan.id, "water sp")
    conversation = reopened.create_conversation("水分子")
    message = reopened.append_message(conversation.id, "user", "你好")
    assert message.seq == 1
    assert reopened.list_messages(conversation.id)[0].content == "你好"
    conversation.draft = "未发送草稿"
    reopened.update_conversation(conversation)
    assert reopened.get_conversation(conversation.id).draft == "未发送草稿"

    assert reopened.get_plan(plan.id).snapshot_payload()["name"] == "water sp"
    assert reopened.list_tasks()[0].id == task.id
    reopened.close()


def test_next_revision_increments(tmp_path: Path):
    store = ProjectStore.create(tmp_path / "rev", "版本")
    structure = store.add_structure("s", "xyz", "1\ns\nH 0 0 0\n", [], charge=0, multiplicity=2)
    for expected in (1, 2, 3):
        plan = PlanRevision(
            id=f"p{expected}",
            project_id=store.project.id,
            name="same",
            revision=store.next_revision("same"),
            structure_id=structure.id,
            options=GaussianOptions(),
            resources=ResourceRequest(),
        )
        assert plan.revision == expected
        store.add_plan(plan)
    store.close()


def test_database_can_be_used_from_worker_thread(tmp_path: Path):
    store = ProjectStore.create(tmp_path / "threaded", "threaded")
    store.log_event("user", "before", "project", "p", "ok")

    def worker() -> list[dict]:
        store.log_event("worker", "probe", "project", "p", "ok")
        return store.list_events()

    with ThreadPoolExecutor(max_workers=1) as pool:
        events = pool.submit(worker).result(timeout=10)
    assert events[0]["action"] == "probe"
    store.close()


def test_conversation_context_settings_and_lifecycle(tmp_path: Path):
    store = ProjectStore.create(tmp_path / "sessions", "sessions")
    conversation = store.create_conversation("上下文")
    conversation.thinking_effort = "max"
    conversation.context_limit = 50000
    conversation.summary = "旧消息摘要"
    conversation.summary_upto_seq = 2
    store.update_conversation(conversation)
    store.append_message(
        conversation.id,
        "assistant",
        "回答",
        tool_calls=[{"name": "project_state"}],
        reasoning_content="思考",
    )
    fresh = store.get_conversation(conversation.id)
    assert fresh.thinking_effort == "max"
    assert fresh.context_limit == 50000
    assert fresh.summary_upto_seq == 2
    assert store.list_messages(conversation.id)[0].reasoning_content == "思考"
    copy = store.duplicate_conversation(conversation.id)
    assert "副本" in copy.title
    assert len(store.list_messages(copy.id)) == 1
    store.delete_conversation(copy.id)
    assert copy.id not in {c.id for c in store.list_conversations()}
    store.close()
