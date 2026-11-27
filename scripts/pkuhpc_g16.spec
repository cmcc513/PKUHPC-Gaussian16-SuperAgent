# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller one-folder build for the Windows desktop app."""

from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

block_cipher = None
project_root = Path(SPECPATH).resolve().parent
source_root = project_root / "src"

# Icon and version resource make the EXE look like a real product in Explorer and in
# SmartScreen's "publisher/version" area (a signature is still needed to clear it).
icon_path = source_root / "pkuhpc_g16" / "resources" / "icons" / "app.ico"
version_path = Path(SPECPATH) / "version_info.txt"

datas = [
    (str(source_root / "pkuhpc_g16" / "resources"), "pkuhpc_g16/resources"),
    (str(project_root / "skills"), "pkuhpc_g16/resources/skills"),
    # Database migrations are read from disk at runtime (Path(database.__file__).parent),
    # so the .sql files must sit next to the frozen module instead of inside the archive.
    (
        str(source_root / "pkuhpc_g16" / "storage" / "migrations"),
        "pkuhpc_g16/storage/migrations",
    ),
]
datas += collect_data_files("cclib")
# Matplotlib ships font/style data files; without them figures fail at runtime.
datas += collect_data_files("matplotlib")

hiddenimports = []
hiddenimports += collect_submodules("asyncssh")
hiddenimports += collect_submodules("keyring.backends")
hiddenimports += collect_submodules("cclib")
hiddenimports += collect_submodules("pypdf")
hiddenimports += collect_submodules("matplotlib")
hiddenimports += collect_submodules("matplotlib.backends")
hiddenimports += ["numpy", "PIL"]
hiddenimports += [
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebChannel",
    "keyring.backends.Windows",
    "sqlite3",
]

a = Analysis(
    [str(Path(SPECPATH) / "launcher.py")],
    pathex=[str(source_root)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tests", "pytest", "gaussian16_input", "gaussian16_log", "PyQt5", "PyQt6", "PySide2", "tkinter"],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="PKUHPC-Gaussian16-SuperAgent",
    debug=False,
    # The workbench needs elevation, so ask for it in the manifest: double-clicking the
    # EXE triggers the UAC prompt instead of failing later.
    uac_admin=True,
    icon=str(icon_path) if icon_path.exists() else None,
    version=str(version_path) if version_path.exists() else None,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="PKUHPC-Gaussian16-SuperAgent",
)
