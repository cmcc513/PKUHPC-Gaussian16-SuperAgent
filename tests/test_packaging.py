"""Packaging metadata: icon assets, version resource, UAC manifest and first-run notice."""

from __future__ import annotations

from pathlib import Path

from PIL import Image

from pkuhpc_g16 import paths

ROOT = Path(__file__).resolve().parents[1]
ICON_DIR = ROOT / "src" / "pkuhpc_g16" / "resources" / "icons"


def test_icon_assets_exist_with_all_windows_sizes():
    ico = ICON_DIR / "app.ico"
    assert ico.exists(), "缺少 app.ico；运行 python scripts/make_icon.py 生成"
    with Image.open(ico) as image:
        sizes = {size for size in image.info.get("sizes", set())}
    assert {(16, 16), (32, 32), (48, 48), (256, 256)} <= sizes, sizes
    png = ICON_DIR / "app-256.png"
    with Image.open(png) as image:
        assert image.size == (256, 256)
        assert image.mode == "RGBA"


def test_paths_point_at_the_bundled_icon():
    icon = paths.icon_file()
    assert icon is not None
    assert icon.name in {"app.ico", "app-256.png"}
    assert icon.exists()


def test_spec_declares_uac_icon_and_version():
    spec = (ROOT / "scripts" / "pkuhpc_g16.spec").read_text(encoding="utf-8")
    assert "uac_admin=True" in spec
    assert "icon=str(icon_path)" in spec
    assert "version=str(version_path)" in spec
    assert (ROOT / "scripts" / "version_info.txt").exists()


def test_spec_bundles_the_database_migrations():
    """Regression: a frozen build without these .sql files dies on first project open."""
    spec = (ROOT / "scripts" / "pkuhpc_g16.spec").read_text(encoding="utf-8")
    assert "storage" in spec and "migrations" in spec
    migrations = ROOT / "src" / "pkuhpc_g16" / "storage" / "migrations"
    names = {path.name for path in migrations.glob("*.sql")}
    assert {"001_init.sql", "006_autonomy.sql"} <= names
    from pkuhpc_g16.storage.database import SCHEMA_VERSION, migration_sql

    assert f"{SCHEMA_VERSION:03d}_" in " ".join(sorted(names))
    assert "CREATE TABLE" in migration_sql("001_init.sql")


def test_missing_migration_gives_an_actionable_error(monkeypatch):
    from pkuhpc_g16.storage import database

    monkeypatch.setattr(database, "migration_dirs", lambda: [ROOT / "nowhere"])
    try:
        database.migration_sql("001_init.sql")
    except FileNotFoundError as exc:
        message = str(exc)
    else:  # pragma: no cover - the guard must trigger
        raise AssertionError("缺少迁移脚本时必须报错")
    assert "001_init.sql" in message
    assert "重新构建" in message


def test_selfcheck_creates_a_project():
    """The packaged self check must touch the database path that failed on a fresh PC."""
    report_text = selfcheck_report()
    assert "[通过] 数据库与项目创建" in report_text


def selfcheck_report() -> str:
    import tempfile

    from pkuhpc_g16 import selfcheck

    with tempfile.TemporaryDirectory(prefix="pkuhpc-selfcheck-test-") as tmp:
        path = Path(tmp) / "report.txt"
        assert selfcheck.run_selfcheck(path) == 0
        return path.read_text(encoding="utf-8")


def test_version_resource_has_publisher_and_product():
    text = (ROOT / "scripts" / "version_info.txt").read_text(encoding="utf-8")
    for field in ("CompanyName", "FileDescription", "ProductName", "ProductVersion", "OriginalFilename"):
        assert field in text
    assert "PKUHPC-Gaussian16-SuperAgent" in text
    assert "not an official PKU release" in text


def test_build_script_writes_the_first_run_notice_and_can_sign():
    script = (ROOT / "scripts" / "build_windows.ps1").read_text(encoding="utf-8-sig")
    assert "首次运行必读.txt" in script
    assert "Unblock-File" in script
    assert "requireAdministrator" in script
    assert "CertThumbprint" in script
    assert "signtool" in script


def test_installer_requires_admin_and_uses_the_icon():
    script = (ROOT / "scripts" / "installer.iss").read_text(encoding="utf-8")
    assert "PrivilegesRequired=admin" in script
    assert "SetupIconFile=..\\src\\pkuhpc_g16\\resources\\icons\\app.ico" in script
    assert "{autopf}" in script


def test_app_sets_the_window_icon_and_taskbar_identity():
    source = (ROOT / "src" / "pkuhpc_g16" / "app.py").read_text(encoding="utf-8")
    assert "setWindowIcon" in source
    assert "SetCurrentProcessExplicitAppUserModelID" in source
    assert "icon_file()" in source


def test_version_is_consistent_across_packaging_metadata():
    """升版本要同时改四处；漏一处就会出现“关于”写 0.3.0、EXE 属性写 0.2.0.0 的错位。"""
    from pkuhpc_g16 import __version__

    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert f'version = "{__version__}"' in pyproject
    version_info = (ROOT / "scripts" / "version_info.txt").read_text(encoding="utf-8")
    assert f"FileVersion', '{__version__}.0'" in version_info
    assert f"ProductVersion', '{__version__}.0'" in version_info
    installer = (ROOT / "scripts" / "installer.iss").read_text(encoding="utf-8")
    assert f'#define MyAppVersion "{__version__}"' in installer
