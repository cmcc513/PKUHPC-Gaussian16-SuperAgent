"""Menu recipes: JSON scripts recorded against a real Multiwfn build.

A recipe is data, never user input: the model can only choose a recipe id and
typed parameters, so it can never push arbitrary numbers into Multiwfn's stdin.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9,+\-.\s]*$")
PLACEHOLDER_RE = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")


class RecipeError(ValueError):
    """Invalid recipe file or invalid parameters for a recipe."""


@dataclass
class RecipeParam:
    name: str
    kind: str  # int | enum | token
    required: bool = False
    default: Any = None
    values: dict[str, str] = field(default_factory=dict)
    pattern: str = ""
    help: str = ""

    @classmethod
    def from_dict(cls, name: str, data: dict[str, Any]) -> "RecipeParam":
        kind = str(data.get("type") or "token")
        if kind not in ("int", "enum", "token"):
            raise RecipeError(f"参数 {name} 的类型 {kind} 不受支持")
        values = {str(k): str(v) for k, v in (data.get("values") or {}).items()}
        if kind == "enum" and not values:
            raise RecipeError(f"参数 {name} 是 enum，但没有 values")
        return cls(
            name=name,
            kind=kind,
            required=bool(data.get("required", False)),
            default=data.get("default"),
            values=values,
            pattern=str(data.get("pattern") or ""),
            help=str(data.get("help") or ""),
        )

    def render(self, value: Any) -> str:
        if value is None:
            value = self.default
        if value is None:
            raise RecipeError(f"缺少参数 {self.name}")
        if self.kind == "enum":
            key = str(value).strip()
            if key not in self.values:
                allowed = "、".join(sorted(self.values))
                raise RecipeError(f"参数 {self.name} 只能是 {allowed}，收到 {value!r}")
            return self.values[key]
        if self.kind == "int":
            try:
                number = int(value)
            except (TypeError, ValueError) as exc:
                raise RecipeError(f"参数 {self.name} 需要整数，收到 {value!r}") from exc
            return str(number)
        text = str(value).strip()
        pattern = self.pattern or TOKEN_RE.pattern
        if not re.match(pattern, text):
            raise RecipeError(f"参数 {self.name} 含非法字符：{value!r}")
        return text


@dataclass
class Recipe:
    id: str
    version: int
    name: str
    description: str
    kind: str  # orbitals | qtaim | charges
    menu: list[str]
    params: dict[str, RecipeParam] = field(default_factory=dict)
    outputs: list[str] = field(default_factory=list)
    expect: list[str] = field(default_factory=list)
    draft: bool = False
    multiwfn_version_min: str = ""
    timeout_s: int = 900
    parser: str = ""
    notes: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Recipe":
        try:
            recipe_id = str(data["id"])
            menu = [str(item) for item in data["menu"]]
        except KeyError as exc:
            raise RecipeError(f"菜谱缺少必填字段：{exc}") from exc
        if not menu:
            raise RecipeError(f"菜谱 {recipe_id} 的 menu 为空")
        params = {
            name: RecipeParam.from_dict(name, spec)
            for name, spec in (data.get("params") or {}).items()
        }
        placeholders = {match.group(1) for line in menu for match in PLACEHOLDER_RE.finditer(line)}
        unknown = placeholders - set(params)
        if unknown:
            raise RecipeError(f"菜谱 {recipe_id} 使用了未声明的占位符：{sorted(unknown)}")
        for name, param in params.items():
            if param.required and name not in placeholders:
                raise RecipeError(f"菜谱 {recipe_id} 的必填参数 {name} 没有出现在 menu 中")
        return cls(
            id=recipe_id,
            version=int(data.get("version", 1)),
            name=str(data.get("name") or recipe_id),
            description=str(data.get("description") or ""),
            kind=str(data.get("kind") or "custom"),
            menu=menu,
            params=params,
            outputs=[str(item) for item in data.get("outputs") or []],
            expect=[str(item) for item in data.get("expect") or []],
            draft=bool(data.get("draft", False)),
            multiwfn_version_min=str(data.get("multiwfn_version_min") or ""),
            timeout_s=int(data.get("timeout_s", 900)),
            parser=str(data.get("parser") or data.get("kind") or ""),
            notes=str(data.get("notes") or ""),
        )

    def render_stdin(self, params: dict[str, Any] | None = None) -> list[str]:
        provided = dict(params or {})
        unknown = set(provided) - set(self.params)
        if unknown:
            raise RecipeError(f"菜谱 {self.id} 不认识参数：{sorted(unknown)}")
        lines: list[str] = []
        for raw in self.menu:
            def replace(match: re.Match[str]) -> str:
                name = match.group(1)
                return self.params[name].render(provided.get(name))

            lines.append(PLACEHOLDER_RE.sub(replace, raw))
        return lines

    def check_version(self, version: str) -> bool:
        if not self.multiwfn_version_min:
            return True
        if not version:
            return False
        return version.strip() >= self.multiwfn_version_min.strip()

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "kind": self.kind,
            "params": {
                name: {
                    "type": param.kind,
                    "required": param.required,
                    "default": param.default,
                    "options": sorted(param.values) if param.kind == "enum" else [],
                    "help": param.help,
                }
                for name, param in self.params.items()
            },
        }


def load_recipe_file(path: Path) -> Recipe:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RecipeError(f"无法读取菜谱 {path.name}：{exc}") from exc
    if not isinstance(data, dict):
        raise RecipeError(f"菜谱 {path.name} 必须是 JSON 对象")
    return Recipe.from_dict(data)


def load_recipes(folder: Path | None = None) -> dict[str, Recipe]:
    """Load every ``*.json`` recipe from ``folder`` (defaults to bundled ones)."""
    if folder is None:
        from ..paths import multiwfn_recipe_dir

        folder = multiwfn_recipe_dir()
    recipes: dict[str, Recipe] = {}
    if not Path(folder).is_dir():
        return recipes
    for path in sorted(Path(folder).glob("*.json")):
        recipe = load_recipe_file(path)
        if recipe.id in recipes:
            raise RecipeError(f"菜谱 id 重复：{recipe.id}（{path.name}）")
        recipes[recipe.id] = recipe
    return recipes
