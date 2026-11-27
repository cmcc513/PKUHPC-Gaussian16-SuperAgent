"""Interactive real-cluster smoke test.

The script opens the same native password/OTP dialog as the app, then uses the
production SSH/SFTP/Slurm layers to:
  1. create ``~/super-agent-test`` and nothing else outside it;
  2. print scheduler partitions, queue and recent accounting;
  3. submit a two-minute, one-core ``echo`` job inside that folder;
  4. poll it through ``SlurmAdapter`` and read its output.

Run from the repository root:
    python scripts/real_cluster_smoke.py --cluster pku-wm2
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from typing import Callable

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from pkuhpc_g16.app import HostKeyPrompt
from pkuhpc_g16.clusters.slurm import SlurmAdapter
from pkuhpc_g16.domain.models import RunState
from pkuhpc_g16.paths import app_data_dir
from pkuhpc_g16.remote.auth import AuthBroker
from pkuhpc_g16.remote.connections import ConnectionManager
from pkuhpc_g16.remote.transport import Transport, quote
from pkuhpc_g16.settings import AppSettings
from pkuhpc_g16.ui.async_bridge import AsyncBridge
from pkuhpc_g16.ui.auth_dialog import AuthDialog, QtAuthHandler

MARKER = "PKUHPC_SMOKE_OK"


@dataclass
class SmokeResult:
    base_dir: str
    job_id: str = ""
    job_name: str = ""
    state: RunState = RunState.UNKNOWN
    output: str = ""
    passed: bool = False
    lines: list[str] = field(default_factory=list)


class SmokeLog:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text("", encoding="utf-8")

    def __call__(self, text: str) -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        line = f"[{stamp}] {text}"
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")


async def _exec(
    transport: Transport,
    label: str,
    command: str,
    log: Callable[[str], None],
    timeout: float = 60,
) -> str:
    result = await transport.run(command, timeout=timeout)
    log(f"$ {label}: {command}")
    if result.stdout.strip():
        log(result.stdout.strip())
    if result.stderr.strip():
        log("stderr: " + result.stderr.strip())
    log(f"exit={result.exit_status}")
    return result.combined


async def run_smoke(
    transport: Transport,
    cluster,
    username: str,
    *,
    log: Callable[[str], None],
    submit: bool = True,
    timeout: float = 180.0,
) -> SmokeResult:
    safe_user = quote(username)
    home_result = await transport.run("echo $HOME", timeout=30)
    home = home_result.stdout.strip()
    if not home.startswith("/"):
        raise RuntimeError(f"无法确定远端 HOME：{home_result.combined[:300]}")
    base = f"{home}/super-agent-test"
    result = SmokeResult(base_dir=base)

    await _exec(
        transport,
        "创建测试工作区",
        f"mkdir -p {quote(base)} && test -d {quote(base)} && ls -ld {quote(base)}",
        log,
    )
    log(f"测试工作区：{base}（本次只在该目录内写入）")

    await _exec(
        transport,
        "身份与主机",
        "pwd; whoami; hostname; echo HOME=$HOME; echo SHELL=$SHELL",
        log,
    )
    await _exec(transport, "Slurm 版本", "sbatch --version; squeue --version; sinfo --version", log)
    await _exec(
        transport,
        "当前队列",
        f"squeue -u {safe_user} -o '%i|%P|%j|%T|%M|%R'",
        log,
    )
    await _exec(
        transport,
        "今日历史",
        f"sacct -u {safe_user} -X -S today -o JobID,JobName,Partition,State,Elapsed,ExitCode",
        log,
        timeout=120,
    )
    await _exec(transport, "分区", "sinfo -h -o '%P|%a|%l|%D|%t'", log)
    await _exec(
        transport,
        "Gaussian 线索（只读）",
        "command -v g16 || true; echo g16root=$g16root; "
        "ls -d ~/g16 ~/soft/g16 ~/software/g16 2>/dev/null || true",
        log,
    )

    if not submit:
        result.passed = True
        return result

    adapter = SlurmAdapter(cluster)
    partitions = await adapter.partitions(transport)
    usable = [p["partition"] for p in partitions if p.get("available", "").lower() == "up"]
    preferred = (cluster.default_partition or "").strip()
    partition = preferred if preferred in usable else (usable[0] if usable else preferred)
    if not partition:
        partition = preferred or "cpu"
        log(f"sinfo 没有返回可用分区，使用配置默认分区 {partition} 尝试提交")
    log(f"提交分区：{partition}（可用分区：{', '.join(usable) or '无'}）")

    stamp = time.strftime("%Y%m%d-%H%M%S")
    job_name = f"pkuhpc-smoke-{stamp}"
    job_dir = f"{base}/smoke-{stamp}"
    script = "\n".join(
        [
            "#!/bin/bash",
            f"#SBATCH -J {job_name}",
            f"#SBATCH -p {partition}",
            "#SBATCH -N 1",
            f"#SBATCH {cluster.ntasks_flag} 1",
            "#SBATCH --time=00:02:00",
            "#SBATCH -o slurm-%j.out",
            "#SBATCH -e slurm-%j.err",
            "",
            "set -euo pipefail",
            f"echo {MARKER}",
            "hostname",
            "date",
            "whoami",
            f"echo SLURM_SUBMIT_DIR=$SLURM_SUBMIT_DIR",
            "",
        ]
    )
    sftp = await transport.sftp()
    await sftp.mkdir(job_dir, exist_ok=True)
    await sftp.write_bytes(f"{job_dir}/smoke.sbatch", script.encode("utf-8"))
    log(f"已上传：{job_dir}/smoke.sbatch")

    result.job_name = job_name
    result.job_id = await adapter.submit(transport, job_dir, "smoke.sbatch", job_name)
    log(f"已提交作业：{result.job_id}（{job_name}）")

    deadline = time.time() + timeout
    last_state = None
    while time.time() < deadline:
        status = await adapter.query(transport, result.job_id)
        result.state = status.state
        if status.state != last_state:
            log(f"作业状态：{status.state.label_zh} / {status.raw or '未知'}")
            last_state = status.state
        if status.state.terminal:
            break
        await asyncio.sleep(5)
    else:
        log(f"等待超过 {timeout:.0f} 秒，作业仍在 {result.state.label_zh}")

    output = ""
    try:
        output = (await sftp.read_bytes(f"{job_dir}/slurm-{result.job_id}.out")).decode(
            "utf-8", errors="replace"
        )
    except Exception as exc:  # noqa: BLE001 - output file can lag behind the state
        log(f"读取 slurm 输出失败：{exc}")
    if output:
        log("---- slurm 输出 ----")
        log(output.rstrip())
    result.output = output
    result.passed = result.state is RunState.COMPLETED and MARKER in output
    return result


class SmokeSignals(QObject):
    log = Signal(str)


class SmokeWindow(QMainWindow):
    def __init__(self, *, cluster_id: str, username: str, submit: bool, timeout: float):
        super().__init__()
        self.setWindowTitle("PKUHPC 真实集群联调自检")
        self.resize(980, 700)
        self.settings = AppSettings.load()
        self.settings.last_cluster_id = cluster_id
        self.settings.virtual_mode = False
        self.settings.default_remote_base = "~/super-agent-test"
        self.settings.save()
        self.submit_job = submit
        self.timeout = timeout
        self.username = username
        self.log_path = app_data_dir() / "logs" / f"real-cluster-{time.strftime('%Y%m%d-%H%M%S')}.log"
        self.log = SmokeLog(self.log_path)
        self.signals = SmokeSignals()
        self.signals.log.connect(self._append)

        self.bridge = AsyncBridge()
        self.handler = QtAuthHandler(self.bridge, self.bridge.loop)
        self.broker = AuthBroker()
        self.broker.set_handler(self.handler)
        self.host_key = HostKeyPrompt(self.bridge)
        self.manager = ConnectionManager(
            self.settings,
            self.broker,
            host_key_prompt=self.host_key,
        )
        self.auth_dialog: AuthDialog | None = None
        self.transport: Transport | None = None
        self._closed = False

        self.handler.signals.challenge.connect(self._on_challenge)
        self.handler.signals.notification.connect(self._on_notification)
        self.host_key.request.connect(self._on_host_key)
        self._build()
        self.log(f"联调日志：{self.log_path}")
        self.log(f"目标集群：{cluster_id}；远端根目录：~/super-agent-test")
        QTimer.singleShot(0, self._start_login)

    def _build(self) -> None:
        root = QWidget()
        layout = QVBoxLayout(root)
        self.status = QLabel("等待登录…")
        layout.addWidget(self.status)
        self.view = QTextBrowser()
        layout.addWidget(self.view, 1)
        row = QHBoxLayout()
        self.close_button = QPushButton("关闭")
        self.close_button.clicked.connect(self.close)
        row.addStretch(1)
        row.addWidget(self.close_button)
        layout.addLayout(row)
        self.setCentralWidget(root)

    def _append(self, text: str) -> None:
        self.view.append(text)
        self.log(text)

    def _thread_log(self, text: str) -> None:
        self.signals.log.emit(text)

    def _on_host_key(self, host: str, fingerprint: str) -> None:
        answer = QMessageBox.question(
            self,
            "核对主机指纹",
            f"首次连接 {host}。\n\n服务器指纹：\n{fingerprint}\n\n"
            "请与北大超算中心公布的值核对。只有确认一致才应信任该主机。",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        self.host_key.resolve(answer == QMessageBox.Yes)

    def _on_challenge(self, challenge) -> None:
        if self.auth_dialog is not None and self.auth_dialog.isVisible():
            self.auth_dialog.update_challenge(challenge)
            return
        self.auth_dialog = AuthDialog(self.handler, challenge, self)
        self.auth_dialog.finished.connect(lambda *_: setattr(self, "auth_dialog", None))
        self.auth_dialog.show()

    def _on_notification(self, event: str, payload: dict) -> None:
        if event in {"connected", "disconnected"}:
            self._append(f"连接事件：{event} {payload}")

    def _start_login(self) -> None:
        username = self.username
        if not username:
            username, ok = QInputDialog.getText(self, "联调登录", "北大超算上机账号")
            if not ok or not username.strip():
                self.close()
                return
            self.username = username.strip()
        self.settings.remembered_username = self.username
        self.settings.save()
        self.status.setText(f"正在登录 {self.settings.last_cluster_id} / {self.username}…")
        self.bridge.submit(
            self.manager.get_login(self.settings.last_cluster_id, self.username, "联调"),
            on_done=self._on_login,
            on_error=self._on_login_error,
        )

    def _on_login(self, transport: Transport) -> None:
        self.transport = transport
        self.status.setText("已登录，开始调度器与任务管理自检…")
        self._append(f"已登录 {transport.username}@{transport.host}")
        if self.auth_dialog:
            self.auth_dialog.close()
            self.auth_dialog = None
        self.bridge.submit(
            run_smoke(
                transport,
                self.settings.cluster(self.settings.last_cluster_id),
                self.username,
                log=self._thread_log,
                submit=self.submit_job,
                timeout=self.timeout,
            ),
            on_done=self._on_done,
            on_error=self._on_error,
        )

    def _on_login_error(self, exc: BaseException) -> None:
        self.status.setText("登录失败")
        self._append(f"登录失败：{exc}")
        QMessageBox.warning(self, "登录失败", str(exc))

    def _on_done(self, result: SmokeResult) -> None:
        self.status.setText("自检通过" if result.passed else "自检未通过")
        self._append(
            f"结果：{'PASS' if result.passed else 'FAIL'}；"
            f"作业 {result.job_id or '未提交'}；状态 {result.state.label_zh}"
        )
        self._append(f"证据目录：{result.base_dir}")
        if result.passed:
            QMessageBox.information(self, "联调自检", "调度器与任务管理链路通过。")
        else:
            QMessageBox.warning(
                self,
                "联调自检",
                f"未通过，请查看窗口或日志：\n{self.log_path}",
            )

    def _on_error(self, exc: BaseException) -> None:
        self.status.setText("自检异常")
        self._append(f"异常：{exc}")
        QMessageBox.warning(self, "联调自检异常", str(exc))

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt API
        if not self._closed:
            self._closed = True
            try:
                asyncio.run_coroutine_threadsafe(self.manager.close_all(), self.bridge.loop).result(timeout=5)
            except Exception:  # noqa: BLE001
                pass
            self.bridge.stop()
        super().closeEvent(event)


def main() -> int:
    parser = argparse.ArgumentParser(description="PKUHPC-Gaussian16-SuperAgent real-cluster smoke test")
    parser.add_argument("--cluster", default="pku-wm2")
    parser.add_argument("--username", default="")
    parser.add_argument("--no-submit", action="store_true", help="only probe; do not submit a Slurm job")
    parser.add_argument("--timeout", type=float, default=180.0)
    args = parser.parse_args()

    app = QApplication(sys.argv)
    window = SmokeWindow(
        cluster_id=args.cluster,
        username=args.username,
        submit=not args.no_submit,
        timeout=args.timeout,
    )
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
