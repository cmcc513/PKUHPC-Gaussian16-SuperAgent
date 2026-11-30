"""Results tab: parsed values, evidence lines, comparison and report export."""

from __future__ import annotations


from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from ..domain.models import ComparisonResult, GaussianReport, RunRecord, ScienceState, Structure
from ..report import render_markdown, write_csv, write_markdown
from ..workflows.service import WorkflowService
from .viewer import StructureViewerDialog
from .widgets import section_title


class ResultsTab(QWidget):
    def __init__(self, bridge, settings, service: WorkflowService, parent=None):
        super().__init__(parent)
        self.bridge = bridge
        self.settings = settings
        self.service = service
        self.comparison: ComparisonResult | None = None
        self._output_structure: Structure | None = None
        self._build()
        self.set_service(service)

    def _build(self) -> None:
        outer = QVBoxLayout(self)
        splitter = QSplitter(Qt.Horizontal)

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.addWidget(section_title("运行"))
        self.run_list = QListWidget()
        self.run_list.setSelectionMode(QListWidget.ExtendedSelection)
        self.run_list.itemSelectionChanged.connect(self._show_selected)
        left_layout.addWidget(self.run_list, 1)
        buttons = QHBoxLayout()
        parse = QPushButton("解析")
        parse.clicked.connect(self._parse_selected)
        buttons.addWidget(parse)
        compare = QPushButton("比较")
        compare.clicked.connect(self._compare)
        buttons.addWidget(compare)
        left_layout.addLayout(buttons)
        left.setMaximumWidth(280)
        splitter.addWidget(left)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        self.tabs = QTabWidget()
        self.summary = QTextBrowser()
        self.tabs.addTab(self.summary, "概要")
        self.frequencies = QTableWidget(0, 4)
        self.frequencies.setHorizontalHeaderLabels(["模式", "频率 (cm⁻¹)", "IR 强度", "约化质量"])
        self.tabs.addTab(self.frequencies, "振动")
        self.thermo = QTableWidget(0, 2)
        self.thermo.setHorizontalHeaderLabels(["量", "值"])
        self.tabs.addTab(self.thermo, "热化学")
        self.comparison_table = QTableWidget(0, 7)
        self.comparison_table.setHorizontalHeaderLabels(
            ["任务", "E (Eh)", "G (Eh)", "ΔG (kcal/mol)", "虚频", "收敛", "终止"]
        )
        self.tabs.addTab(self.comparison_table, "比较")
        self.report_view = QTextBrowser()
        self.tabs.addTab(self.report_view, "报告预览")
        from .wavefunction_panel import WavefunctionPanel

        self.wavefunction = WavefunctionPanel(self.bridge, self.settings, self.service)
        self.tabs.addTab(self.wavefunction, "波函数分析")
        right_layout.addWidget(self.tabs, 1)

        actions = QHBoxLayout()
        export_md = QPushButton("导出 Markdown")
        export_md.clicked.connect(self._export_markdown)
        actions.addWidget(export_md)
        export_csv = QPushButton("导出 CSV")
        export_csv.clicked.connect(self._export_csv)
        actions.addWidget(export_csv)
        self.output_structure_button = QPushButton("查看输出分子结构")
        self.output_structure_button.setEnabled(False)
        self.output_structure_button.clicked.connect(self._view_output_structure)
        actions.addWidget(self.output_structure_button)
        open_log = QPushButton("打开日志")
        open_log.clicked.connect(self._open_log)
        actions.addWidget(open_log)
        actions.addStretch(1)
        self.status = QLabel("")
        actions.addWidget(self.status)
        right_layout.addLayout(actions)
        splitter.addWidget(right)
        splitter.setSizes([260, 780])
        outer.addWidget(splitter)

    def set_service(self, service: WorkflowService) -> None:
        self.service = service
        self.comparison = None
        if hasattr(self, "wavefunction"):
            self.wavefunction.set_service(service)
        self.refresh_runs()

    def refresh_runs(self) -> None:
        self.run_list.clear()
        for run in self.service.store.list_runs():
            if not run.job_id:
                continue
            has_log = self.service.local_log(run) is not None
            task_type = self.service.task_type(run)
            item = QListWidgetItem(
                f"{run.display_name}"
                + (f" · {task_type}" if task_type else "")
                + f" · {run.state.label_zh} {'✓日志' if has_log else '无日志'}"
            )
            item.setData(Qt.UserRole, run.id)
            self.run_list.addItem(item)
        if self.run_list.count():
            self.run_list.setCurrentRow(0)
            self._show_selected()

    def _selected_runs(self) -> list[RunRecord]:
        runs = []
        for item in self.run_list.selectedItems():
            try:
                runs.append(self.service.store.get_run(item.data(Qt.UserRole)))
            except KeyError:
                continue
        return runs

    def focus_run(self, run_id: str) -> bool:
        for row in range(self.run_list.count()):
            item = self.run_list.item(row)
            if item.data(Qt.UserRole) == run_id:
                self.run_list.setCurrentItem(item)
                self._show_selected()
                return True
        return False

    def _show_selected(self) -> None:
        runs = self._selected_runs()
        if not runs:
            return
        run = runs[0]
        if hasattr(self, "wavefunction"):
            self.wavefunction.set_run(run)
            if len(runs) > 1:
                self.wavefunction.status.setText("波函数分析只处理单个运行")
        report = self.service.report(run)
        self._output_structure: Structure | None = None
        self.output_structure_button.setEnabled(False)
        if report is None:
            self.summary.setHtml("<p>还没有解析该运行的日志。点击“解析”或到“任务监控”同步。</p>")
            self.frequencies.setRowCount(0)
            self.thermo.setRowCount(0)
            return
        self._render_report(report, run)

    def _render_report(self, report: GaussianReport, run: RunRecord) -> None:
        job = report.job
        if job is None:
            self.summary.setHtml("<p>日志中没有作业段。</p>")
            return
        if job.geometry:
            plan = self.service.store.get_plan(run.plan_id)
            charge = job.charge if job.charge is not None else plan.options.charge
            multiplicity = job.multiplicity if job.multiplicity is not None else plan.options.multiplicity
            xyz = "\n".join(atom.as_xyz() for atom in job.geometry)
            self._output_structure = Structure(
                id="",
                project_id=self.service.store.project.id,
                name=f"{run.display_name} · 输出结构",
                source_format="log",
                source_text=xyz,
                atoms=list(job.geometry),
                charge=charge,
                multiplicity=multiplicity,
            )
            self.output_structure_button.setEnabled(True)
        checks = self.service.store.list_checks(run.id)
        observations = self.service.store.list_observations(run.id)
        lines = [
            f"<h3>{run.display_name}</h3>",
            f"<span style='color:#8b949e'>任务类型：{self.service.task_type(run) or '—'}　集群作业名：{run.job_name}</span><br>",
            f"<b>终止状态</b>：{report.terminated}　<b>科学检查</b>：{run.science_state.label_zh}<br>"
            f"<b>Gaussian</b>：{report.program} {report.version}　<b>日志</b>：{report.path or run.local_dir}<br>"
            f"<b>SHA256</b>：<code>{report.sha256 or '未记录'}</code>",
            "<hr><b>关键数值</b><ul>",
        ]
        if job.energy_hartree is not None:
            line = job.scf_energies[-1].line if job.scf_energies else 0
            lines.append(f"<li>SCF 电子能量：{job.energy_hartree:.8f} Eh（第 {line} 行）</li>")
        thermo = job.thermochemistry
        if thermo.free_energy_hartree is not None:
            lines.append(
                f"<li>自由能 G：{thermo.free_energy_hartree:.8f} Eh"
                f"（第 {thermo.lines.get('sum_g', 0)} 行，{thermo.temperature_k or '?'} K）</li>"
            )
        if job.imaginary_frequencies:
            lines.append(f"<li style='color:#ff7b72'>虚频：{job.imaginary_frequencies}</li>")
        elif job.frequencies:
            low = min(job.frequencies, key=lambda f: f.value_cm1)
            lines.append(f"<li>最低频率：{low.value_cm1:.1f} cm⁻¹</li>")
        if job.geometry:
            lines.append(f"<li>最终结构：{len(job.geometry)} 原子（第 {job.geometry_line} 行）</li>")
        lines.append("</ul>")
        if checks:
            lines.append("<b>检查明细</b><ul>")
            for check in checks:
                state = check["state"]
                label = ScienceState(state).label_zh if state in ScienceState._value2member_map_ else state
                lines.append(f"<li>{check['name']}：{label}　{check['detail']}</li>")
            lines.append("</ul>")
        if observations:
            lines.append("<b>观测值</b><ul>")
            for obs in observations:
                lines.append(f"<li>{obs.quantity} = {obs.value:.8g} {obs.unit}（第 {obs.line} 行）</li>")
            lines.append("</ul>")
        self.summary.setHtml("".join(lines))

        self.frequencies.setRowCount(0)
        for index, freq in enumerate(job.frequencies[:100]):
            self.frequencies.insertRow(index)
            values = [
                str(index + 1),
                f"{freq.value_cm1:.2f}",
                "" if freq.intensity is None else f"{freq.intensity:.2f}",
                "" if freq.reduced_mass is None else f"{freq.reduced_mass:.3f}",
            ]
            for column, value in enumerate(values):
                self.frequencies.setItem(index, column, QTableWidgetItem(value))

        self.thermo.setRowCount(0)
        rows = [
            ("温度 (K)", thermo.temperature_k),
            ("压力 (atm)", thermo.pressure_atm),
            ("ZPE 校正 (Eh)", thermo.zpe_correction_hartree),
            ("热校正 G (Eh)", thermo.thermal_correction_gibbs_hartree),
            ("E + ZPE (Eh)", thermo.sum_electronic_zpe_hartree),
            ("E + H (Eh)", thermo.sum_electronic_thermal_enthalpy_hartree),
            ("E + G (Eh)", thermo.sum_electronic_thermal_gibbs_hartree),
            ("ZPE (kJ/mol)", thermo.zpe_j_per_mol / 1000 if thermo.zpe_j_per_mol else None),
            ("分子量 (amu)", thermo.molecular_mass_amu),
        ]
        for index, (name, value) in enumerate(rows):
            self.thermo.insertRow(index)
            self.thermo.setItem(index, 0, QTableWidgetItem(name))
            self.thermo.setItem(index, 1, QTableWidgetItem("" if value is None else f"{value:.6f}"))

    # -- actions ----------------------------------------------------------
    def _parse_selected(self) -> None:
        runs = self._selected_runs()
        if not runs:
            return
        errors = []
        for run in runs:
            try:
                if self.service.local_log(run) is None:
                    errors.append(f"{run.display_name}：还没有本地日志")
                    continue
                self.service.parse(run)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{run.display_name}：{exc}")
        self.refresh_runs()
        self._show_selected()
        self.status.setText("解析完成" + (f"；{len(errors)} 个失败" if errors else ""))
        if errors:
            QMessageBox.warning(self, "部分解析失败", "\n".join(errors))

    def _compare(self) -> None:
        runs = self._selected_runs()
        if len(runs) < 2:
            QMessageBox.information(self, "比较", "请选择两个或多个已有日志的运行。")
            return
        self.set_comparison(self.service.compare([run.id for run in runs]))

    def set_comparison(self, result: ComparisonResult) -> None:
        self.comparison = result
        self.comparison_table.setRowCount(0)
        for index, entry in enumerate(result.entries):
            self.comparison_table.insertRow(index)
            values = [
                entry.label,
                "" if entry.electronic_energy_hartree is None else f"{entry.electronic_energy_hartree:.8f}",
                "" if entry.gibbs_hartree is None else f"{entry.gibbs_hartree:.8f}",
                "" if entry.relative_gibbs_kcal is None else f"{entry.relative_gibbs_kcal:.2f}",
                str(entry.imaginary_count),
                "是" if entry.converged else "否",
                "是" if entry.normal_termination else "否",
            ]
            for column, value in enumerate(values):
                self.comparison_table.setItem(index, column, QTableWidgetItem(value))
        self.tabs.setCurrentIndex(3)
        note = (
            f"ΔG = {result.delta_g_kcal:.2f} kcal/mol"
            if result.delta_g_kcal is not None
            else "ΔG 不可用"
        )
        if not result.comparable:
            note += "；需要复核：" + "；".join(result.issues[:4])
        self.status.setText(note)

    def _report_context(self):
        runs = self._selected_runs() or [r for r in self.service.store.list_runs() if r.job_id][:2]
        reports = {run.id: self.service.report(run) for run in runs if self.service.report(run)}
        plan = self.service.store.get_plan(runs[0].plan_id) if runs else None
        structure = self.service.store.get_structure(plan.structure_id) if plan else None
        checks = {run.id: self.service.store.list_checks(run.id) for run in runs}
        comparison = self.comparison
        if comparison is None and len(runs) >= 2:
            comparison = self.service.compare([run.id for run in runs])
        return runs, reports, plan, structure, checks, comparison

    def _export_markdown(self) -> None:
        runs, reports, plan, structure, checks, comparison = self._report_context()
        if not runs:
            QMessageBox.information(self, "导出", "没有可导出的运行。")
            return
        text = render_markdown(
            project=self.service.store.project,
            plan=plan,
            structure=structure,
            runs=runs,
            reports=reports,
            comparison=comparison,
            checks=checks,
        )
        self.report_view.setMarkdown(text)
        self.tabs.setCurrentIndex(4)
        target = self.service.store.report_path(f"{plan.name if plan else 'report'}-报告.md")
        write_markdown(target, text)
        self.status.setText(f"已导出 {target}")

    def _export_csv(self) -> None:
        runs, _, _, _, _, comparison = self._report_context()
        if comparison is None:
            QMessageBox.information(self, "导出", "请先比较至少两个运行。")
            return
        target = self.service.store.report_path("结果数据.csv")
        write_csv(target, comparison)
        self.status.setText(f"已导出 {target}")

    def _view_output_structure(self) -> None:
        if self._output_structure is None:
            QMessageBox.information(self, "输出结构", "当前日志中没有可用的分子结构。")
            return
        StructureViewerDialog(self._output_structure, self).exec()

    def _open_log(self) -> None:
        runs = self._selected_runs()
        if not runs:
            return
        path = self.service.local_log(runs[0])
        if path:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
