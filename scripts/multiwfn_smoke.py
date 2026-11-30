"""End-to-end check of MultiwfnService against the real local Multiwfn build."""

from __future__ import annotations

import asyncio
import pathlib
import shutil
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path("src").resolve()))


async def main() -> int:
    from pkuhpc_g16.multiwfn.service import MultiwfnService
    from pkuhpc_g16.remote.auth import AuthBroker, ScriptedAuthHandler
    from pkuhpc_g16.remote.connections import ConnectionManager
    from pkuhpc_g16.remote.virtual import VirtualTransportFactory, reset_virtual_cluster
    from pkuhpc_g16.settings import AppSettings
    from pkuhpc_g16.storage.project_store import ProjectStore
    from pkuhpc_g16.workflows.service import WorkflowService

    dist = pathlib.Path.home() / "AppData/Local/PKUHPC-Gaussian16-SuperAgent/multiwfn-dist"
    cluster = reset_virtual_cluster()
    settings = AppSettings()
    settings.virtual_mode = True
    settings.last_cluster_id = "pku-wm1"
    settings.remembered_username = "demo"
    settings.save = lambda *args, **kwargs: None  # type: ignore[assignment]
    settings.multiwfn.enabled = True
    settings.multiwfn.exe_path = str(dist / "Multiwfn.exe")
    root = pathlib.Path(tempfile.mkdtemp(prefix="mwfn-service-"))
    store = ProjectStore.create(root / "project", "波函数分析")
    broker = AuthBroker(ScriptedAuthHandler(["pku-demo", "123456"] * 20))
    manager = ConnectionManager(settings, broker, virtual_factory=VirtualTransportFactory(cluster, broker))
    service = WorkflowService(store, settings, manager)
    multiwfn = MultiwfnService(settings, service)
    try:
        print("status:", multiwfn.status().to_dict())
        benzene = dist / "examples/benzene.fch"
        copy = root / "benzene.fch"
        shutil.copyfile(benzene, copy)
        result = await multiwfn.analyze("orbitals.cube", fchk_path=str(copy), params={"orbitals": "HOMO,LUMO", "quality": "low"})
        print("orbitals:", result.call.status, result.data.get("cubes"), result.images)
        print("  content:", result.content)
        oxirane = dist / "examples/oxirane.fchk"
        copy2 = root / "oxirane.fchk"
        shutil.copyfile(oxirane, copy2)
        qtaim = await multiwfn.analyze("qtaim.topology", fchk_path=str(copy2))
        print("qtaim:", qtaim.call.status, len(qtaim.data.get("bcp") or []), qtaim.images)
        print("  content:", qtaim.content)
        charges = await multiwfn.analyze("charges.mulliken", fchk_path=str(copy2))
        print("charges:", charges.call.status, charges.images)
        print("  content:", charges.content)
        print("history:", [c.recipe_id for c in multiwfn.history()])
        out = multiwfn.read_output(charges.call.id, 1, 3)
        print("read_output:", out["total_lines"], out["lines"][:2])
    finally:
        await manager.close_all()
        store.close()
        shutil.rmtree(root, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
