"""Validate the Gaussian skill library.

Checks every ``*/SKILL.md`` under the skills directory against the library
conventions, and (when present) cross-checks ``manifest.json``.

Usage:
    python skills/tools/validate_skills.py
    python skills/tools/validate_skills.py --strict

Requires PyYAML (already used by the desktop app's build environment).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover - friendly message
    print("缺少 PyYAML，请先 pip install pyyaml", file=sys.stderr)
    raise SystemExit(2)

SKILLS_ROOT = Path(__file__).resolve().parent.parent
MANIFEST = SKILLS_ROOT / "manifest.json"

REQUIRED_KEYS = [
    "id",
    "name",
    "version",
    "category",
    "difficulty",
    "task_kind",
    "default_task",
    "description",
    "triggers",
    "keywords",
    "requires_tools",
    "required_inputs",
    "acceptance",
    "steps",
    "sources",
    "updated",
]
CATEGORIES = {"决策", "输入", "任务", "诊断", "输出", "环境"}
DIFFICULTIES = {"core", "advanced"}
TASK_KINDS = {
    "single_point",
    "opt",
    "opt_freq",
    "freq",
    "ts",
    "irc",
    "scan",
    "td",
    "nmr",
    "custom",
    "",
}
# Tool names registered by pkuhpc_g16.agent.tools.ToolRegistry.
TOOLS = {
    "project_state",
    "get_panel_state",
    "focus_panel",
    "add_structure",
    "create_plan",
    "preview_plan",
    "get_plan_input",
    "set_plan_input",
    "read_run_file",
    "list_batch",
    "add_to_batch",
    "remove_from_batch",
    "submit_batch",
    "request_submission",
    "submit_plan",
    "list_runs",
    "rename_run",
    "refresh_run",
    "sync_run",
    "parse_run",
    "compare_runs",
    "read_log_summary",
    "search_literature",
    "remote_list",
    "remote_read_text",
    "cancel_run",
    "gaussian_status",
    "update_plan",
    "structure_from_smiles",
    "clear_batch",
    "list_skills",
    "read_skill",
    "list_attachments",
    "read_attachment",
    "wait_for_runs",
    "plot_chart",
    "run_python",
    "measure_geometry",
    "edit_geometry",
    "interpolate_path",
    "render_structure",
    "audit_constraints",
    "cluster_settings",
    "list_partitions",
}
BODY_SECTIONS = [
    "什么时候用",
    "不适用与转交",
    "前置信息",
    "标准流程",
    "输入与关键词模板",
    "验收清单",
    "常见失败与诊断",
    "向用户报告的口径",
    "来源与延伸阅读",
]
URL_RE = re.compile(r"^https?://sobereva\.com/(\d+)$")


def split_frontmatter(text: str) -> tuple[dict, str]:
    if not text.startswith("---"):
        raise ValueError("文件必须以 YAML frontmatter 开头")
    end = text.find("\n---", 3)
    if end < 0:
        raise ValueError("frontmatter 没有结束标记 ---")
    raw = text[3:end]
    body = text[end + 4 :]
    data = yaml.safe_load(raw)
    if not isinstance(data, dict):
        raise ValueError("frontmatter 必须是 YAML 映射")
    return data, body


def check_skill(path: Path) -> list[str]:
    errs: list[str] = []
    try:
        meta, body = split_frontmatter(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001 - report, do not crash
        return [f"无法解析 frontmatter: {exc}"]

    for key in REQUIRED_KEYS:
        if key not in meta:
            errs.append(f"缺少字段 {key}")
    if errs:
        return errs

    skill_dir = path.parent.name
    if meta["id"] != skill_dir:
        errs.append(f"id={meta['id']!r} 与目录名 {skill_dir!r} 不一致")
    if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", str(meta["id"])):
        errs.append("id 必须是 kebab-case")
    if meta["category"] not in CATEGORIES:
        errs.append(f"category 必须是 {sorted(CATEGORIES)} 之一")
    if meta["difficulty"] not in DIFFICULTIES:
        errs.append(f"difficulty 必须是 {sorted(DIFFICULTIES)} 之一")
    if meta["task_kind"] not in TASK_KINDS:
        errs.append(f"task_kind 非法: {meta['task_kind']!r}")
    if meta["task_kind"] != meta["default_task"]:
        errs.append("task_kind 与 default_task 必须一致（咨询类技能两者均为空字符串）")
    desc = str(meta["description"])
    if not 20 <= len(desc) <= 120:
        errs.append(f"description 长度应为 20–120 字（当前 {len(desc)}）")
    if not str(meta["version"]):
        errs.append("version 不能为空")
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(meta["updated"])):
        errs.append("updated 必须是 YYYY-MM-DD")

    for field, lo, hi in (("triggers", 3, 8), ("keywords", 3, 12), ("acceptance", 2, 6), ("steps", 3, 8)):
        value = meta[field]
        if not isinstance(value, list) or not lo <= len(value) <= hi:
            errs.append(f"{field} 必须是 {lo}–{hi} 项的列表")
        elif any(not str(item).strip() for item in value):
            errs.append(f"{field} 含空项")

    tools = meta["requires_tools"]
    if not isinstance(tools, list) or not tools:
        errs.append("requires_tools 不能为空")
    else:
        unknown = [t for t in tools if t not in TOOLS]
        if unknown:
            errs.append(f"未知工具名: {', '.join(map(str, unknown))}")

    sources = meta["sources"]
    if not isinstance(sources, list) or not sources:
        errs.append("sources 不能为空")
    else:
        has_sobereva = False
        for source in sources:
            if not isinstance(source, dict) or not {"id", "title", "url"} <= set(source):
                errs.append(f"sources 项必须含 id/title/url: {source!r}")
                continue
            url = str(source["url"])
            if url.startswith("internal:"):
                # Workbench-authored skills cite their own docs/code instead of an article.
                if not url[len("internal:") :].strip():
                    errs.append(f"source {source['id']} 的 internal 路径为空")
            else:
                has_sobereva = True
                match = URL_RE.match(url)
                if not match or match.group(1) != str(source["id"]):
                    errs.append(f"source {source['id']} 的 url 与 id 不匹配: {url}")
            if not str(source["title"]).strip():
                errs.append(f"source {source['id']} 缺少标题")

    h1 = re.search(r"^# (.+)$", body, re.MULTILINE)
    if not h1:
        errs.append("正文缺少一级标题")
    elif h1.group(1).strip() != str(meta["name"]).strip():
        errs.append("正文一级标题应与 name 一致")
    for section in BODY_SECTIONS:
        if not re.search(rf"^##\s+{re.escape(section)}\s*$", body, re.MULTILINE):
            errs.append(f"缺少二级标题: {section}")
    line_count = len(body.splitlines())
    if line_count < 80:
        errs.append(f"正文过短（{line_count} 行），至少 80 行")
    if line_count > 400:
        errs.append(f"正文过长（{line_count} 行），建议不超过 400 行")

    # The copyright note is mandatory for skills derived from Sobereva articles.
    if has_sobereva and "版权归 Sobereva 所有" not in body:
        errs.append("正文末尾缺少版权声明（版权归 Sobereva 所有，仅摘要与链接引用）")

    # Do not paste long verbatim blocks (heuristic: any single quoted paragraph > 300 chars
    # copied from the article would be hard to detect; instead flag suspiciously long lines).
    for lineno, line in enumerate(body.splitlines(), 1):
        if len(line) > 500:
            errs.append(f"第 {lineno} 行超过 500 字，疑似大段复制原文")

    return errs


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser()
    parser.add_argument("--strict", action="store_true", help="把 manifest 缺失/不一致也当错误")
    args = parser.parse_args()

    skill_files = sorted(
        p
        for p in SKILLS_ROOT.rglob("SKILL.md")
        if ".build" not in p.parts and "tools" not in p.parts
    )
    if not skill_files:
        print("没有找到任何技能文件", file=sys.stderr)
        return 2

    failed = False
    ids: dict[str, Path] = {}
    for path in skill_files:
        errs = check_skill(path)
        rel = path.relative_to(SKILLS_ROOT)
        meta = {}
        try:
            meta, _ = split_frontmatter(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            pass
        skill_id = str(meta.get("id", ""))
        if skill_id:
            if skill_id in ids:
                errs.append(f"id 重复: {skill_id}（另见 {ids[skill_id]}）")
            ids[skill_id] = path
        if errs:
            failed = True
            print(f"[FAIL] {rel}")
            for err in errs:
                print(f"       - {err}")
        else:
            print(f"[ OK ] {rel}  ({meta.get('name')})")

    if MANIFEST.exists():
        try:
            manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            print(f"[FAIL] manifest.json 解析失败: {exc}")
            return 1
        entries = manifest.get("skills", [])
        manifest_ids = {str(e.get("id")) for e in entries}
        missing = set(ids) - manifest_ids
        extra = manifest_ids - set(ids)
        if missing:
            msg = f"manifest.json 缺少技能: {', '.join(sorted(missing))}"
            print(f"[FAIL] {msg}")
            failed = failed or args.strict
        if extra:
            print(f"[FAIL] manifest.json 有不存在于目录的技能: {', '.join(sorted(extra))}")
            failed = True
        for entry in entries:
            target = SKILLS_ROOT / str(entry.get("path", ""))
            if not str(entry.get("path", "")).endswith("SKILL.md") or not target.exists():
                print(f"[FAIL] manifest 中 {entry.get('id')} 的 path 不存在: {entry.get('path')}")
                failed = True
    elif args.strict:
        print("[FAIL] 缺少 manifest.json")
        failed = True

    print()
    if failed:
        print(f"校验失败：{len(skill_files)} 个技能文件存在问题。")
        return 1
    print(f"校验通过：{len(skill_files)} 个技能，{len(ids)} 个唯一 id。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
