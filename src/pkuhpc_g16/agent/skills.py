"""Built-in skills: core playbooks plus the Sobereva Gaussian skill library.

The workbench ships two layers:

* :data:`CORE_SKILLS` — three short, hard-coded playbooks that mirror the
  minimum viable workflow (environment check, minimum check, conformer
  comparison).  They keep working when the library folder is missing.
* the skill library under ``skills/`` — 17 ``SKILL.md`` documents plus
  ``manifest.json``.  The catalog goes into the system prompt; the body is
  loaded on demand through the ``read_skill`` tool (progressive disclosure).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from ..paths import skill_library_dir

FRONTMATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.DOTALL)
SECTION_RE = re.compile(r"(?m)^##\s+(.+?)\s*$")
MAX_BODY_CHARS = 18_000


@dataclass
class Skill:
    id: str
    name: str
    description: str
    default_task: str
    required: list[str] = field(default_factory=list)
    acceptance: list[str] = field(default_factory=list)
    steps: list[str] = field(default_factory=list)
    category: str = ""
    difficulty: str = ""
    triggers: list[str] = field(default_factory=list)
    keywords: list[str] = field(default_factory=list)
    tools: list[str] = field(default_factory=list)
    sources: list[dict[str, str]] = field(default_factory=list)
    path: str = ""

    @property
    def task_label(self) -> str:
        return self.default_task or "咨询/决策"

    def prompt_line(self) -> str:
        if not self.path:
            return (
                f"- {self.name}（{self.id}｜{self.default_task}）：{self.description} "
                f"验收：{'; '.join(self.acceptance)}"
            )
        triggers = "、".join(self.triggers[:3])
        suffix = f" 触发：{triggers}" if triggers else ""
        return f"- {self.name}（{self.id}｜{self.task_label}）：{self.description}{suffix}"


CORE_SKILLS = [
    Skill(
        id="water-sp-verify",
        name="水分子单点能验证",
        description="用于确认 Gaussian 环境可用；读取 SCF 能量与正常终止。",
        default_task="single_point",
        required=["structure", "method", "basis", "nproc", "mem"],
        acceptance=["Normal termination", "读到 SCF 能量", "电荷/多重度与方案一致"],
        steps=["探测或安装 Gaussian", "生成水分子单点输入", "提交并监控", "解析能量"],
    ),
    Skill(
        id="minimum-check",
        name="极小点检查",
        description="优化 + 频率；确认无虚频、热化学完整，可作为自由能依据。",
        default_task="opt_freq",
        required=["structure", "method", "basis", "solvent", "temperature"],
        acceptance=["Optimization completed", "无虚频", "存在 Sum of electronic and thermal Free Energies"],
        steps=["优化", "频率", "检查虚频与低频", "读取 G"],
    ),
    Skill(
        id="conformer-compare",
        name="两个给定构象的相对稳定性",
        description="在两个构象上做同一方法的 opt+freq，比较 ΔG；先确认不是同一构象。",
        default_task="opt_freq",
        required=["two structures", "same method", "same solvent", "same temperature", "same charge/spin"],
        acceptance=[
            "两个运行都正常终止",
            "都收敛到极小点",
            "条件完全一致",
            "重原子 RMSD 表明构象不同",
        ],
        steps=["建立 A/B 方案", "分别预检", "提交", "同步日志", "比较 ΔG 并核对证据"],
    ),
]


def split_frontmatter(text: str) -> tuple[str, str]:
    """Return ``(frontmatter, body)``; frontmatter is empty when absent."""
    match = FRONTMATTER_RE.match(text)
    if not match:
        return "", text
    return match.group(1), text[match.end():]


def _manifest_entries(root: Path) -> list[dict]:
    manifest_path = root / "manifest.json"
    if not manifest_path.exists():
        return []
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    entries = payload.get("skills")
    return entries if isinstance(entries, list) else []


def _skill_from_entry(entry: dict) -> Skill:
    return Skill(
        id=str(entry.get("id", "")),
        name=str(entry.get("name", "")),
        description=str(entry.get("description", "")),
        default_task=str(entry.get("default_task", "") or entry.get("task_kind", "")),
        required=[str(item) for item in entry.get("required", [])],
        acceptance=[str(item) for item in entry.get("acceptance", [])],
        steps=[str(item) for item in entry.get("steps", [])],
        category=str(entry.get("category", "")),
        difficulty=str(entry.get("difficulty", "")),
        triggers=[str(item) for item in entry.get("triggers", [])],
        keywords=[str(item) for item in entry.get("keywords", [])],
        tools=[str(item) for item in entry.get("tools", [])],
        sources=[
            {
                "id": str(src.get("id", "")),
                "title": str(src.get("title", "")),
                "url": str(src.get("url", "")),
            }
            for src in entry.get("sources", [])
            if isinstance(src, dict)
        ],
        path=str(entry.get("path", "")),
    )


@lru_cache(maxsize=1)
def library_skills() -> list[Skill]:
    """Skills described by ``skills/manifest.json``; empty when the library is absent."""
    return [
        _skill_from_entry(entry)
        for entry in _manifest_entries(skill_library_dir())
        if entry.get("id")
    ]


@lru_cache(maxsize=1)
def all_skills() -> list[Skill]:
    library = library_skills()
    library_ids = {item.id for item in library}
    merged = list(library)
    merged.extend(item for item in CORE_SKILLS if item.id not in library_ids)
    return merged


SKILLS = all_skills()


def skills_prompt(limit_triggers: int = 3) -> str:
    lines: list[str] = []
    for item in SKILLS:
        if not item.path:
            lines.append(item.prompt_line())
            continue
        triggers = "、".join(item.triggers[:limit_triggers])
        lines.append(
            f"- {item.name}（{item.id}｜{item.task_label}）：{item.description}"
            + (f" 触发：{triggers}" if triggers else "")
        )
    return "\n".join(lines)


def skill(skill_id: str) -> Skill | None:
    return next((item for item in SKILLS if item.id == skill_id), None)


def skill_document(skill_id: str) -> Path | None:
    entry = skill(skill_id)
    if entry is None or not entry.path:
        return None
    path = skill_library_dir() / entry.path
    return path if path.exists() else None


def skill_sections(skill_id: str) -> list[str]:
    path = skill_document(skill_id)
    if path is None:
        return []
    _, body = split_frontmatter(path.read_text(encoding="utf-8"))
    return SECTION_RE.findall(body)


def read_skill_text(
    skill_id: str,
    section: str = "",
    max_chars: int = MAX_BODY_CHARS,
) -> tuple[str, list[str]]:
    """Return ``(text, remaining_sections)`` for one skill.

    ``remaining_sections`` lists headings cut off by ``max_chars`` so the caller
    can fetch them one at a time.
    """
    path = skill_document(skill_id)
    if path is None:
        raise KeyError(skill_id)
    _, body = split_frontmatter(path.read_text(encoding="utf-8"))
    body = body.strip()
    if section:
        headings = SECTION_RE.findall(body)
        matched = next((head for head in headings if section.lower() in head.lower()), "")
        if not matched:
            raise KeyError(f"{skill_id}#{section}")
        start = body.find(f"## {matched}")
        rest = body[start + len(matched) + 3:]
        following = SECTION_RE.search(rest)
        end = start + len(matched) + 3 + (following.start() if following else len(rest))
        return body[start:end].strip(), []
    if len(body) <= max_chars:
        return body, []
    cut = body[:max_chars]
    remaining = [head for head in SECTION_RE.findall(body) if f"## {head}" not in cut]
    return cut.rstrip() + "\n\n…（正文已截断，可用 section 参数读取剩余章节）", remaining


def _bigrams(text: str) -> set[str]:
    compact = re.sub(r"\s+", "", (text or "").lower())
    return {compact[index: index + 2] for index in range(len(compact) - 1)}


def _similarity(left: str, right: str) -> float:
    first, second = _bigrams(left), _bigrams(right)
    if not first or not second:
        return 0.0
    return 2 * len(first & second) / (len(first) + len(second))


SEGMENT_RE = re.compile(r"[，,。；;！!？?：:\n、]+")


def match_skills(text: str, limit: int = 3) -> list[str]:
    """Cheap trigger/keyword prefilter used only as a hint for the model.

    Triggers are Chinese sentences and users rarely repeat them verbatim, so
    each trigger is compared against punctuation-split fragments with both
    substring and character-bigram overlap tests.
    """
    haystack = (text or "").lower()
    if not haystack.strip():
        return []
    segments = [part.strip().lower() for part in SEGMENT_RE.split(haystack) if len(part.strip()) >= 2]
    segments = segments or [haystack]
    scored: list[tuple[float, str]] = []
    for item in SKILLS:
        best_trigger = 0.0
        for trigger in item.triggers:
            lowered = trigger.strip().lower()
            if not lowered:
                continue
            if lowered in haystack:
                best_trigger = max(best_trigger, 3.0)
                continue
            similarity = max(_similarity(segment, lowered) for segment in segments)
            if similarity >= 0.5:
                best_trigger = max(best_trigger, 2.0)
            elif similarity >= 0.3:
                best_trigger = max(best_trigger, 1.0)
        keyword_hits = sum(1 for keyword in item.keywords if keyword and keyword.lower() in haystack)
        score = best_trigger + min(keyword_hits, 3)
        if score >= 2:
            scored.append((score, item.id))
    scored.sort(key=lambda pair: (-pair[0], pair[1]))
    if not scored:
        return []
    top = scored[0][0]
    return [skill_id for score, skill_id in scored if score >= top][:limit]
