"""Single entry point for wavefunction analysis.

Both the GUI and the agent call :class:`MultiwfnService`; nothing else may start
``Multiwfn.exe``.  The service owns the gate (is Multiwfn usable?), the input
resolution (run vs. local file), the work directory, the recipe execution, the
invariant checks, the project artefacts and the ``multiwfn_calls`` bookkeeping.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..domain.errors import AppError
from ..domain.models import MultiwfnCall, Observation, new_id, utcnow
from ..paths import multiwfn_work_root
from ..settings import AppSettings, MultiwfnConfig
from ..workflows.service import WorkflowService
from . import artifacts as artifacts_module
from . import locator
from . import render as render_module
from .fchk import (
    FchkError,
    FchkInfo,
    FchkInput,
    compress_ranges,
    parse_fchk,
    parse_orbital_selection,
    resolve_input as resolve_fchk_input,
)
from .locator import MultiwfnInfo, MultiwfnUnavailable
from .recipe import Recipe, RecipeError, load_recipes
from .runner import RunOutcome, decode_output, run_recipe

SCHEME_RECIPES = {
    "mulliken": "charges.mulliken",
    "hirshfeld": "charges.hirshfeld",
}
DEFAULT_ORBITALS = "HOMO,LUMO"
CUBE_PREVIEW_MAX_POINTS = 64

_RUN_LOCK = asyncio.Lock()


class MultiwfnError(AppError):
    """Analysis failed for a reason the user can act on."""

    def __init__(self, message: str, *, next_step: str = "", detail: str = "", object: str = ""):
        super().__init__(
            category="multiwfn",
            message=message,
            object=object,
            next_step=next_step,
            detail=detail,
        )


@dataclass
class AnalysisResult:
    call: MultiwfnCall
    outcome: RunOutcome | None
    data: dict[str, Any] = field(default_factory=dict)
    images: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    content: str = ""

    def to_dict(self) -> dict:
        return {
            "call_id": self.call.id,
            "recipe_id": self.call.recipe_id,
            "status": self.call.status,
            "data": self.data,
            "images": self.images,
            "notes": self.notes,
        }


class MultiwfnService:
    def __init__(self, settings: AppSettings, service: WorkflowService):
        self.settings = settings
        self.service = service
        self._recipes: dict[str, Recipe] | None = None

    # -- configuration ---------------------------------------------------
    @property
    def config(self) -> MultiwfnConfig:
        return self.settings.multiwfn

    def status(self, *, use_cache: bool = True) -> MultiwfnInfo:
        return locator.probe(self.config, use_cache=use_cache)

    def require(self) -> MultiwfnInfo:
        info = self.status()
        if not info.usable:
            raise MultiwfnUnavailable(info)
        return info

    def save_config(self) -> None:
        try:
            self.settings.save()
        except Exception:  # noqa: BLE001 - saving must never break a probe
            pass

    # -- recipes ---------------------------------------------------------
    def recipes(self, *, include_draft: bool = False) -> dict[str, Recipe]:
        if self._recipes is None:
            self._recipes = load_recipes()
        if include_draft:
            return dict(self._recipes)
        return {key: value for key, value in self._recipes.items() if not value.draft}

    def recipe(self, recipe_id: str) -> Recipe:
        recipes = self.recipes()
        recipe = recipes.get(recipe_id)
        if recipe is None:
            raise MultiwfnError(
                "该分析尚未启用",
                next_step="在“波函数分析”子页里选择列出的分析类型。",
                detail=f"未知或仍为草稿的菜谱：{recipe_id}",
            )
        return recipe

    def recipe_for_scheme(self, scheme: str) -> Recipe:
        key = (scheme or "mulliken").strip().lower()
        recipe_id = SCHEME_RECIPES.get(key)
        if recipe_id is None:
            raise MultiwfnError(
                f"暂不支持 {scheme} 电荷",
                next_step="可选：" + "、".join(sorted(SCHEME_RECIPES)) + "（其余方案待录制后启用）。",
            )
        return self.recipe(recipe_id)

    # -- inputs ----------------------------------------------------------
    def resolve_input(self, *, run_id: str = "", fchk_path: str = "") -> FchkInput:
        try:
            return resolve_fchk_input(
                run_id=run_id, fchk_path=fchk_path, run_fchk_lookup=self.service.local_fchk
            )
        except FchkError as exc:
            raise MultiwfnError(str(exc), next_step="先下载 fchk，或指定一个本地波函数文件。") from exc

    # -- history ---------------------------------------------------------
    def history(self, run_id: str = "", limit: int = 50) -> list[MultiwfnCall]:
        return self.service.store.list_multiwfn_calls(run_id, limit=limit)

    def get_call(self, call_id: str) -> MultiwfnCall | None:
        return self.service.store.get_multiwfn_call(call_id)

    def read_output(self, call_id: str, start_line: int = 1, max_lines: int = 200) -> dict:
        call = self.get_call(call_id)
        if call is None:
            raise MultiwfnError("找不到该次分析记录", detail=f"call_id={call_id}")
        path = self.service.store.abspath(call.stdout_relpath) if call.stdout_relpath else None
        if path is None or not path.exists():
            raise MultiwfnError(
                "这次分析没有保存输出",
                next_step="重新运行一次分析（输出会随项目保存）。",
                detail=call.stdout_relpath,
            )
        lines = decode_output(path.read_bytes()).splitlines()
        start = max(1, int(start_line or 1))
        count = max(1, min(2000, int(max_lines or 200)))
        window = lines[start - 1 : start - 1 + count]
        return {
            "call_id": call_id,
            "total_lines": len(lines),
            "start_line": start,
            "lines": [f"{start + offset:5d}| {line}" for offset, line in enumerate(window)],
        }

    # -- analysis --------------------------------------------------------
    async def analyze(
        self,
        recipe_id: str,
        *,
        run_id: str = "",
        fchk_path: str = "",
        params: dict[str, Any] | None = None,
        render: bool = True,
    ) -> AnalysisResult:
        info = self.require()
        recipe = self.recipe(recipe_id)
        if not recipe.check_version(info.version):
            raise MultiwfnError(
                f"菜谱要求 Multiwfn ≥ {recipe.multiwfn_version_min}，当前 {info.version}",
                next_step="升级 Multiwfn 后重试，或改用其它分析。",
            )
        wavefunction = self.resolve_input(run_id=run_id, fchk_path=fchk_path)
        try:
            fchk_info = parse_fchk(wavefunction.path)
        except FchkError as exc:
            raise MultiwfnError(f"无法读取波函数：{exc}", next_step="换一个完整的 fchk 文件。") from exc
        resolved = self._resolve_params(recipe, params or {}, fchk_info)
        async with _RUN_LOCK:
            return await asyncio.to_thread(
                self._execute, recipe, resolved, wavefunction, fchk_info, info, render
            )

    # -- internals -------------------------------------------------------
    def _resolve_params(self, recipe: Recipe, params: dict[str, Any], fchk_info: FchkInfo) -> dict[str, Any]:
        resolved = dict(params)
        if "quality" in recipe.params and not resolved.get("quality"):
            resolved["quality"] = self.config.quality
        if recipe.kind == "orbitals":
            selection = str(resolved.get("orbitals") or DEFAULT_ORBITALS)
            try:
                indices = parse_orbital_selection(selection, fchk_info)
            except FchkError as exc:
                raise MultiwfnError(str(exc), next_step="写成 HOMO/LUMO 或轨道序号，例如 HOMO,LUMO 或 21-22。") from exc
            resolved["orbitals"] = compress_ranges(indices)
            resolved["_indices"] = indices
        try:
            recipe.render_stdin({key: value for key, value in resolved.items() if not key.startswith("_")})
        except RecipeError as exc:
            raise MultiwfnError(f"参数不合适：{exc}", next_step="检查参数后重试。") from exc
        return resolved

    def _workdir(self, call_id: str) -> Path:
        path = multiwfn_work_root() / call_id
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _stage_input(self, source: Path, workdir: Path) -> Path:
        """Hard-link the wavefunction (fall back to a copy that is removed later)."""
        target = workdir / "input.fchk"
        if target.exists():
            target.unlink()
        try:
            os.link(source, target)
        except OSError:
            shutil.copyfile(source, target)
        return target

    def _artifact_dir(self, call_id: str) -> Path:
        root = self.service.store.root / "multiwfn" / call_id
        root.mkdir(parents=True, exist_ok=True)
        return root

    def _execute(
        self,
        recipe: Recipe,
        params: dict[str, Any],
        wavefunction: FchkInput,
        fchk_info: FchkInfo,
        info: MultiwfnInfo,
        render: bool,
    ) -> AnalysisResult:
        store = self.service.store
        call_id = new_id("mwfn")
        workdir = self._workdir(call_id)
        notes: list[str] = []
        if wavefunction.note:
            notes.append(wavefunction.note)
        staged = self._stage_input(wavefunction.path, workdir)
        settings_text = locator.settings_ini_text(
            self.config, template=locator.template_settings_text(self.config.exe_path)
        )
        settings_path = workdir / "settings.ini"
        settings_path.write_text(settings_text, encoding="utf-8")
        stdin_lines = recipe.render_stdin(
            {key: value for key, value in params.items() if not key.startswith("_")}
        )
        call = MultiwfnCall(
            id=call_id,
            project_id=store.project.id,
            run_id=wavefunction.run_id,
            recipe_id=recipe.id,
            recipe_version=recipe.version,
            multiwfn_version=info.version,
            workdir=str(workdir),
            params_json=json.dumps(
                {key: value for key, value in params.items() if not key.startswith("_")},
                ensure_ascii=False,
            ),
            input_relpath=store.relpath(wavefunction.path)
            if _inside(wavefunction.path, store.root)
            else str(wavefunction.path),
            input_sha256=wavefunction.sha256,
            status="running",
        )
        store.upsert_multiwfn_call(call)
        outcome = run_recipe(
            recipe,
            stdin_lines,
            exe_path=self.config.exe_path,
            workdir=workdir,
            input_name=staged.name,
            settings_path=settings_path,
            timeout_s=self.config.timeout_s or recipe.timeout_s,
        )
        data: dict[str, Any] = {}
        images: list[str] = []
        status = outcome.status
        error = "" if outcome.ok else outcome.error
        if outcome.ok:
            try:
                data, images, extra_notes = self._parse(
                    recipe, params, outcome, fchk_info, call_id, render
                )
                notes.extend(extra_notes)
            except (artifacts_module.ArtifactError, MultiwfnError) as exc:
                status = "failed"
                error = f"结果解析失败：{exc}"
        call.status = status
        call.error = error
        call.finished_at = utcnow()
        call.result_json = json.dumps(data, ensure_ascii=False)
        artifact_dir = self._artifact_dir(call_id)
        copied = self._copy_artifacts(outcome, artifact_dir)
        call.stdout_relpath = store.relpath(copied["stdout"]) if "stdout" in copied else ""
        for name, path in copied.items():
            if name == "stdout" or not call.run_id:
                # ``files`` is keyed by run; external-fchk calls keep their artefacts
                # in ``multiwfn/<call_id>/`` and list them in ``result_json``.
                continue
            role = "figure" if path.suffix.lower() == ".png" else (
                "cube" if path.suffix.lower() == ".cub" else "multiwfn_log"
            )
            store.upsert_file(
                call.run_id,
                f"{role}:{call_id}:{name}",
                store.relpath(path),
                "",
                size=path.stat().st_size,
            )
        store.upsert_multiwfn_call(call)
        store.log_event(
            "user", "multiwfn.run", "run", call.run_id or call.id, status,
            {"recipe": recipe.id, "call_id": call_id, "seconds": round(outcome.duration_s, 1)},
        )
        if call.run_id:
            self._record_observations(call, data, notes)
        if not self.config.keep_workdir:
            self._cleanup(workdir, staged)
        content = self._summary(recipe, call, data, notes)
        images_rel = [
            store.relpath(Path(item)) if _inside(Path(item), store.root) else item for item in images
        ]
        return AnalysisResult(
            call=call,
            outcome=outcome,
            data=data,
            images=images_rel,
            notes=notes,
            content=content,
        )

    def _cleanup(self, workdir: Path, staged: Path) -> None:
        try:
            if staged.exists():
                staged.unlink()
        except OSError:
            pass
        if not self.config.keep_workdir:
            shutil.rmtree(workdir, ignore_errors=True)

    def _copy_artifacts(self, outcome: RunOutcome, target: Path) -> dict[str, Path]:
        copied: dict[str, Path] = {}
        if outcome.stdout_path.exists():
            destination = target / "stdout.log"
            shutil.copyfile(outcome.stdout_path, destination)
            copied["stdout"] = destination
        for item in outcome.artifacts:
            destination = target / item.name
            shutil.copyfile(item, destination)
            copied[item.name] = destination
        return copied

    def _parse(
        self,
        recipe: Recipe,
        params: dict[str, Any],
        outcome: RunOutcome,
        fchk_info: FchkInfo,
        call_id: str,
        render: bool,
    ) -> tuple[dict[str, Any], list[str], list[str]]:
        text = outcome.stdout_tail
        full_text = (
            decode_output(outcome.stdout_path.read_bytes())
            if outcome.stdout_path.exists()
            else text
        )
        notes: list[str] = []
        data: dict[str, Any] = {
            "recipe": recipe.id,
            "parser_version": artifacts_module.PARSER_VERSION,
            "multiwfn_version": self.status().version,
            "duration_s": round(outcome.duration_s, 2),
        }
        images: list[str] = []
        artifact_dir = self._artifact_dir(call_id)
        if recipe.kind == "orbitals":
            data.update(self._parse_orbitals(params, outcome, full_text, fchk_info, artifact_dir))
        elif recipe.kind == "qtaim":
            data.update(self._parse_qtaim(outcome, fchk_info, artifact_dir, notes))
        elif recipe.kind == "charges":
            data.update(self._parse_charges(recipe, full_text, fchk_info, artifact_dir, notes))
        if render:
            try:
                images = render_module.render_for_recipe(
                    recipe, data, fchk_info, artifact_dir, atoms_from=outcome
                )
            except Exception as exc:  # noqa: BLE001 - a missing figure must not fail the run
                notes.append(f"配图跳过：{exc}")
        if images:
            data["images"] = [Path(item).name for item in images]
        return data, images, notes

    def _parse_orbitals(
        self,
        params: dict[str, Any],
        outcome: RunOutcome,
        full_text: str,
        fchk_info: FchkInfo,
        artifact_dir: Path,
    ) -> dict[str, Any]:
        exports = artifacts_module.orbital_exports(full_text)
        if not exports:
            raise artifacts_module.ArtifactError("输出里没有 orbital 导出记录")
        cubes = []
        indices = params.get("_indices") or []
        by_index = {item["index"]: item["file"] for item in exports}
        for index in indices:
            name = by_index.get(index)
            if not name:
                continue
            path = outcome.workdir / name
            if not path.exists():
                continue
            cube = artifacts_module.read_cube(path)
            mismatch = artifacts_module.check_cube_matches(
                cube, fchk_info.natoms, fchk_info.coords_bohr
            )
            if mismatch:
                raise MultiwfnError(mismatch, next_step="确认 fchk 与作业结构一致后重跑。")
            cubes.append(
                {
                    "index": index,
                    "label": fchk_info.label(index),
                    "file": name,
                    "points": cube.npoints,
                    "energy": fchk_info.orbital_energy(index),
                }
            )
        if not cubes:
            raise artifacts_module.ArtifactError("没有生成可用的 cube 文件")
        homo = fchk_info.homo_index
        energies = {item["label"]: item["energy"] for item in cubes}
        summary = artifacts_module.parse_orbitals_summary(full_text)
        if "HOMO" in energies and "LUMO" in energies and summary.get("gap"):
            homo_e = energies["HOMO"]
            lumo_e = energies["LUMO"]
            if homo_e is not None and lumo_e is not None:
                expected = round(lumo_e - homo_e, 6)
                if abs(expected - summary["gap"]) > 1e-3:
                    raise MultiwfnError(
                        "Multiwfn 报告的 HOMO-LUMO gap 与 fchk 轨道能量不一致",
                        next_step="确认分析对象与日志一致。",
                        detail=f"fchk {expected} vs Multiwfn {summary['gap']}",
                    )
        return {
            "cubes": cubes,
            "homo_index": homo,
            "homo_energy": fchk_info.homo_energy(),
            "lumo_energy": fchk_info.lumo_energy(),
            "gap": (fchk_info.lumo_energy() - fchk_info.homo_energy())
            if fchk_info.homo_energy() is not None and fchk_info.lumo_energy() is not None
            else None,
            "quality": params.get("quality", ""),
        }

    def _parse_qtaim(
        self,
        outcome: RunOutcome,
        fchk_info: FchkInfo,
        artifact_dir: Path,
        notes: list[str],
    ) -> dict[str, Any]:
        workdir = outcome.workdir
        cps_path = next(iter(sorted(workdir.glob("CPs.txt"))), None)
        bpcp_path = next(iter(sorted(workdir.glob("bpcp.txt"))), None)
        prop_path = next(iter(sorted(workdir.glob("*CPprop.txt"))), None)
        if cps_path is None:
            raise artifacts_module.ArtifactError("没有生成 CPs.txt")
        cps = artifacts_module.parse_cps_txt(cps_path)
        bpcp = artifacts_module.parse_bpcp(bpcp_path) if bpcp_path else []
        props = artifacts_module.parse_cp_props(prop_path) if prop_path else []
        if props:
            notes.append(f"CPprop.txt 解析了 {len(props)} 个临界点的 ρ/∇²ρ/ε")
        else:
            notes.append("没有找到 CPprop.txt，ρ/∇²ρ/ε 未提供")
        nuclear = [cp for cp in cps if cp["type"] == "(3,-3)"]
        if len(nuclear) != fchk_info.natoms:
            raise MultiwfnError(
                "QTAIM 的核临界点数量与原子数不一致",
                next_step="QTAIM 搜索可能没有收敛，检查 fchk 是否完整。",
                detail=f"(3,-3) {len(nuclear)} 个 vs {fchk_info.natoms} 个原子",
            )
        bcp = [cp for cp in cps if cp["type"] == "(3,-1)"]
        rcp = [cp for cp in cps if cp["type"] == "(3,+1)"]
        props_by_index = {item["index"]: item for item in props}
        enriched = []
        for cp in bcp:
            extra = props_by_index.get(cp["index"], {})
            atoms = next((item["atoms"] for item in bpcp if item["index"] == cp["index"]), [])
            enriched.append(
                {
                    **cp,
                    "atoms": atoms,
                    "rho": extra.get("rho"),
                    "laplacian": extra.get("laplacian"),
                    "ellipticity": extra.get("ellipticity"),
                }
            )
        return {
            "n_atoms": fchk_info.natoms,
            "nuclear_cps": len(nuclear),
            "bcp": enriched,
            "rcp": rcp,
            "cp_count": len(cps),
            "files": [path.name for path in (cps_path, bpcp_path, prop_path) if path is not None],
        }

    def _parse_charges(
        self,
        recipe: Recipe,
        full_text: str,
        fchk_info: FchkInfo,
        artifact_dir: Path,
        notes: list[str],
    ) -> dict[str, Any]:
        parser = artifacts_module.CHARGE_PARSERS.get(recipe.parser)
        if parser is None:
            raise artifacts_module.ArtifactError(f"没有 {recipe.parser} 解析器")
        atoms, total = parser(full_text)
        observed_sum = sum(item["charge"] for item in atoms)
        expected = fchk_info.total_charge
        if total is not None and abs(total - expected) > 1e-3:
            raise MultiwfnError(
                "电荷求和与体系总电荷不一致",
                next_step="确认 fchk 与体系一致；总电荷来自波函数文件。",
                detail=f"Multiwfn 报告 {total}，应为 {expected}",
            )
        if abs(observed_sum - expected) > 1e-3:
            raise MultiwfnError(
                "逐原子电荷求和与体系总电荷不一致",
                next_step="电荷表可能被截断，重新运行分析。",
                detail=f"求和 {observed_sum:.6f}，应为 {expected}",
            )
        notes.append(f"电荷求和校验通过（{observed_sum:+.6f} ≈ {expected}）")
        return {
            "scheme": recipe.id.split(".", 1)[-1],
            "atoms": atoms,
            "total_charge": total,
            "sheet": "charges",
        }

    def _record_observations(self, call: MultiwfnCall, data: dict[str, Any], notes: list[str]) -> None:
        store = self.service.store
        observations: list[Observation] = []
        prefix = f"multiwfn.{call.recipe_id}"
        store.delete_observations_like(call.run_id, "multiwfn.")
        for item in data.get("bcp", []) or []:
            label = "-".join(str(atom.get("element", "?")) for atom in item.get("atoms") or []) or item.get(
                "index", "cp"
            )
            for quantity, unit in (("rho", "a.u."), ("ellipticity", ""), ("laplacian", "a.u.")):
                value = item.get(quantity)
                if value is None:
                    continue
                observations.append(
                    Observation(
                        id=new_id("obs"),
                        project_id=store.project.id,
                        run_id=call.run_id,
                        quantity=f"{prefix}.{quantity}",
                        value=float(value),
                        unit=unit,
                        raw_value=str(value),
                        section=f"BCP {label}",
                        parser_version=artifacts_module.PARSER_VERSION,
                    )
                )
        for item in data.get("atoms", []) or []:
            charge = item.get("charge")
            if charge is None:
                continue
            observations.append(
                Observation(
                    id=new_id("obs"),
                    project_id=store.project.id,
                    run_id=call.run_id,
                    quantity=f"{prefix}.charge",
                    value=float(charge),
                    unit="e",
                    raw_value=str(charge),
                    section=f"atom {item.get('atom')}({item.get('element')})",
                    parser_version=artifacts_module.PARSER_VERSION,
                )
            )
        for key in ("homo_energy", "lumo_energy", "gap"):
            value = data.get(key)
            if value is None:
                continue
            observations.append(
                Observation(
                    id=new_id("obs"),
                    project_id=store.project.id,
                    run_id=call.run_id,
                    quantity=f"{prefix}.{key}",
                    value=float(value),
                    unit="a.u.",
                    raw_value=str(value),
                    section="orbitals",
                    parser_version=artifacts_module.PARSER_VERSION,
                )
            )
        if observations:
            store.add_observations(call.run_id, observations)

    def _summary(self, recipe: Recipe, call: MultiwfnCall, data: dict[str, Any], notes: list[str]) -> str:
        head = f"{recipe.name}（{call.status}）"
        if call.status != "ok":
            return f"{head}：{call.error}"
        if recipe.kind == "orbitals":
            cubes = data.get("cubes") or []
            labels = "、".join(f"{item['label']}(#{item['index']})" for item in cubes)
            gap = data.get("gap")
            gap_text = f"，gap {gap:.4f} a.u." if isinstance(gap, float) else ""
            return f"{head}：已导出 {len(cubes)} 个轨道 cube（{labels}）{gap_text}"
        if recipe.kind == "qtaim":
            return (
                f"{head}：{data.get('cp_count')} 个临界点，"
                f"{len(data.get('bcp') or [])} 个键临界点，{len(data.get('rcp') or [])} 个环临界点"
            )
        atoms = data.get("atoms") or []
        return f"{head}：{len(atoms)} 个原子的 {data.get('scheme')} 电荷，总和 {sum(a['charge'] for a in atoms):+.4f} e"


def _inside(path: Path, root: Path) -> bool:
    try:
        Path(path).resolve().relative_to(Path(root).resolve())
        return True
    except (ValueError, OSError):
        return False
