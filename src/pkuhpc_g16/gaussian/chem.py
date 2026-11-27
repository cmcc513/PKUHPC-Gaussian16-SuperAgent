"""Optional RDKit helper: build a starting geometry from SMILES or a common name."""

from __future__ import annotations

from dataclasses import dataclass

from ..domain.models import Atom, Structure, formula_from_atoms, sha256_text

ALIASES = {
    "water": "O",
    "水": "O",
    "h2o": "O",
    "methanol": "CO",
    "甲醇": "CO",
    "ethanol": "CCO",
    "乙醇": "CCO",
    "benzene": "c1ccccc1",
    "苯": "c1ccccc1",
    "toluene": "Cc1ccccc1",
    "甲苯": "Cc1ccccc1",
    "acetonitrile": "CC#N",
    "乙腈": "CC#N",
    "acetone": "CC(=O)C",
    "丙酮": "CC(=O)C",
    "dichloromethane": "ClCCl",
    "二氯甲烷": "ClCCl",
    "butane": "CCCC",
    "正丁烷": "CCCC",
    "丁烷": "CCCC",
    "ethane": "CC",
    "乙烷": "CC",
    "methane": "C",
    "甲烷": "C",
    "ammonia": "N",
    "氨": "N",
    "carbon dioxide": "O=C=O",
    "二氧化碳": "O=C=O",
}

SMILES_CHARS = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789@+-[]()=#$/\\%.")


class ChemError(ValueError):
    pass


@dataclass
class EmbeddedStructure:
    atoms: list[Atom]
    charge: int
    multiplicity: int
    xyz_text: str
    name: str

    def to_structure(self) -> Structure:
        return Structure(
            id="",
            project_id="",
            name=self.name,
            source_format="xyz",
            source_text=self.xyz_text,
            atoms=self.atoms,
            charge=self.charge,
            multiplicity=self.multiplicity,
            sha256=sha256_text(self.xyz_text),
        )


def looks_like_smiles(text: str) -> bool:
    value = text.strip()
    return bool(value) and len(value) <= 200 and all(c in SMILES_CHARS for c in value) and any(
        c.isalpha() for c in value
    )


def resolve_name(name: str) -> str | None:
    key = name.strip().lower()
    if key in ALIASES:
        return ALIASES[key]
    # a name like "butane (anti)" or "正丁烷构象"
    for alias, smiles in ALIASES.items():
        if alias and alias in key:
            return smiles
    return None


def embed_smiles(smiles: str, name: str = "", seed: int = 20261120, conformers: int = 10) -> EmbeddedStructure:
    try:
        from rdkit import Chem
        from rdkit.Chem import AllChem
    except ImportError as exc:  # pragma: no cover - optional dependency
        raise ChemError("需要安装 RDKit（pip install rdkit）才能从 SMILES 生成结构") from exc
    mol = Chem.MolFromSmiles(smiles)
    if mol is None:
        raise ChemError(f"无法解析 SMILES：{smiles}")
    mol = Chem.AddHs(mol)
    params = AllChem.ETKDGv3()
    params.randomSeed = seed
    if AllChem.EmbedMultipleConfs(mol, numConfs=max(1, conformers), params=params) == 0:
        raise ChemError("3D 嵌入失败；请直接提供 XYZ 结构")
    try:
        AllChem.MMFFOptimizeMoleculeConfs(mol, maxIters=500)
    except Exception:  # noqa: BLE001 - UFF-friendly molecules may lack MMFF parameters
        pass
    conf_id = 0
    energies = []
    for cid in range(mol.GetNumConformers()):
        props = AllChem.MMFFGetMoleculeProperties(mol)
        forcefield = AllChem.MMFFGetMoleculeForceField(mol, props, confId=cid) if props else None
        energies.append(forcefield.CalcEnergy() if forcefield else 0.0)
    if energies:
        conf_id = min(range(len(energies)), key=lambda i: energies[i])
    conformer = mol.GetConformer(conf_id)
    atoms = []
    for index, atom in enumerate(mol.GetAtoms()):
        position = conformer.GetAtomPosition(index)
        atoms.append(Atom(atom.GetSymbol(), position.x, position.y, position.z))
    charge = sum(atom.GetFormalCharge() for atom in mol.GetAtoms())
    radicals = sum(atom.GetNumRadicalElectrons() for atom in mol.GetAtoms())
    electrons = sum(atom.GetAtomicNum() for atom in mol.GetAtoms()) - charge
    multiplicity = max(1, radicals + 1)
    if electrons % 2 == 0:
        multiplicity = max(1, multiplicity if multiplicity % 2 == 1 else 1)
    else:
        multiplicity = max(2, multiplicity if multiplicity % 2 == 0 else 2)
    title = name or smiles
    xyz = f"{len(atoms)}\n{title}\n" + "\n".join(a.as_xyz(6) for a in atoms) + "\n"
    return EmbeddedStructure(atoms, charge, multiplicity, xyz, title)


def structure_from_name(name: str) -> EmbeddedStructure:
    smiles = resolve_name(name)
    if smiles is None:
        raise ChemError(f"无法识别名称 {name!r}；请提供 SMILES 或上传结构文件")
    return embed_smiles(smiles, name)


def formula_of(atoms: list[Atom]) -> str:
    return formula_from_atoms([a.symbol for a in atoms])
