"""Design tab: structure, method, resources, preview and batch submission."""

from __future__ import annotations

import asyncio
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from ..domain.models import GaussianOptions, ResourceRequest, Structure, TaskKind
from ..gaussian import chem
from ..gaussian.gjf import parse_structure
from ..gaussian.input_builder import normalise_custom_input
from ..workflows.service import WorkflowService
from .viewer import StructureViewerDialog
from .widgets import CollapsibleSection, section_title

SOLVENTS = ["", "water", "methanol", "ethanol", "acetonitrile", "dichloromethane", "toluene", "thf", "dmso", "dmf"]


# Height of the two collapsed section headers; the form never asks for less.
FORM_HEADER_HEIGHT = 96


class DesignTab(QWidget):
    status_message = Signal(str)
    submitted = Signal(object)

    def __init__(self, bridge, settings, service: WorkflowService, parent=None):
        super().__init__(parent)
        self.bridge = bridge
        self.settings = settings
        self.service = service
        self.current_plan_id = ""
        self.current_snapshot = ""
        self.current_custom_input = ""
        self._preview_ok = False
        self._structures = []
        self._build()
        self.set_service(service)

    def _build(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 8, 8, 8)
        main_splitter = QSplitter(Qt.Horizontal)
        outer.addWidget(main_splitter)

        batch_panel = QWidget()
        batch_layout = QVBoxLayout(batch_panel)
        batch_layout.setContentsMargins(0, 0, 8, 0)
        batch_layout.addWidget(section_title("批次"))
        self.batch_summary = QLabel("尚未加入计算实验")
        self.batch_summary.setWordWrap(True)
        self.batch_summary.setStyleSheet("color:#8b949e;")
        batch_layout.addWidget(self.batch_summary)
        self.batch_list = QListWidget()
        self.batch_list.setToolTip("点击批次中的方案可在右侧查看输入、脚本和预检结果")
        self.batch_list.itemClicked.connect(self._show_batch_plan)
        batch_layout.addWidget(self.batch_list, 1)
        batch_buttons = QHBoxLayout()
        remove_batch = QPushButton("删除选中")
        remove_batch.clicked.connect(self._remove_selected_batch)
        batch_buttons.addWidget(remove_batch)
        clear_batch = QPushButton("清空")
        clear_batch.clicked.connect(self._clear_batch)
        batch_buttons.addWidget(clear_batch)
        batch_layout.addLayout(batch_buttons)
        self.submit_batch_button = QPushButton("提交批次")
        self.submit_batch_button.setToolTip("一次批准并提交左侧批次中的全部计算实验")
        self.submit_batch_button.setStyleSheet(
            "QPushButton { background:#238636; color:white; padding:6px 16px; border-radius:4px; }"
            "QPushButton:disabled { background:#21262d; color:#6e7681; border:1px solid #30363d; }"
        )
        self.submit_batch_button.setEnabled(False)
        self.submit_batch_button.clicked.connect(self._submit_batch)
        batch_layout.addWidget(self.submit_batch_button)
        batch_hint = QLabel("Agent 可以把方案加入或移出批次；提交批次需要你在这里点一次。")
        batch_hint.setWordWrap(True)
        batch_hint.setStyleSheet("color:#8b949e; font-size:11px;")
        batch_layout.addWidget(batch_hint)
        batch_panel.setMaximumWidth(300)
        batch_panel.setMinimumWidth(220)
        main_splitter.addWidget(batch_panel)

        right_panel = QWidget()
        right_panel_layout = QVBoxLayout(right_panel)
        right_panel_layout.setContentsMargins(8, 0, 0, 0)
        main_splitter.addWidget(right_panel)

        generate_row = QHBoxLayout()
        self.generate_button = QPushButton("生成方案")
        self.generate_button.setToolTip("按上面的表单生成方案并预览；不会自动加入批次")
        self.generate_button.clicked.connect(self._generate)
        generate_row.addWidget(self.generate_button)
        generate_hint = QLabel("用上面表单里的结构、方法与资源生成方案；改动表单后重新生成。")
        generate_hint.setWordWrap(True)
        generate_hint.setStyleSheet("color:#8b949e; font-size:11px;")
        generate_row.addWidget(generate_hint, 1)
        right_panel_layout.addLayout(generate_row)

        # Collapsed by default: the Agent usually builds plans, so the preview gets the space.
        self.form_scroll = QScrollArea()
        self.form_scroll.setWidgetResizable(True)
        self.form_scroll.setFrameShape(QScrollArea.NoFrame)
        self.form_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.form_host = QWidget()
        form_layout = QVBoxLayout(self.form_host)
        form_layout.setContentsMargins(0, 0, 0, 0)
        form_layout.setSpacing(6)
        self.form_scroll.setWidget(self.form_host)
        # Stretch lets an open section claim spare height (up to its max) while the minimum
        # stays at header height, so opening it never resizes the window.
        right_panel_layout.addWidget(self.form_scroll, 2)

        self.structure_box = CollapsibleSection("1 · 问题与结构", expanded=False)
        structure_layout = QHBoxLayout()
        self.structure_combo = QComboBox()
        self.structure_combo.setMinimumWidth(200)
        structure_layout.addWidget(QLabel("结构"))
        structure_layout.addWidget(self.structure_combo, 1)
        import_button = QPushButton("导入 XYZ/SDF/GJF")
        import_button.clicked.connect(self._import_structure)
        structure_layout.addWidget(import_button)
        self.smiles_input = QLineEdit()
        self.smiles_input.setPlaceholderText("SMILES，例如 CCCC")
        structure_layout.addWidget(self.smiles_input)
        smiles_button = QPushButton("从 SMILES 生成")
        smiles_button.clicked.connect(self._from_smiles)
        structure_layout.addWidget(smiles_button)
        view_button = QPushButton("三维查看")
        view_button.clicked.connect(self._view_structure)
        structure_layout.addWidget(view_button)
        self.structure_box.body_layout.addLayout(structure_layout)
        form_layout.addWidget(self.structure_box)

        self.method_box = CollapsibleSection("2 · 计算方法与资源", expanded=False)
        grid = QGridLayout()
        self.method_box.body_layout.addLayout(grid)
        self.plan_name = QLineEdit()
        self.task_combo = QComboBox()
        for kind in TaskKind:
            self.task_combo.addItem(kind.label_zh, kind)
        self.task_combo.setCurrentIndex(list(TaskKind).index(TaskKind.OPT_FREQ))
        self.method_input = QLineEdit("B3LYP")
        self.basis_input = QLineEdit("6-31G(d)")
        self.charge_spin = QSpinBox()
        self.charge_spin.setRange(-10, 10)
        self.multiplicity_spin = QSpinBox()
        self.multiplicity_spin.setRange(1, 10)
        self.solvent_combo = QComboBox()
        self.solvent_combo.setEditable(True)
        self.solvent_combo.addItems(SOLVENTS)
        self.solvent_model = QComboBox()
        self.solvent_model.addItems(["smd", "cpcm", "pcm", "none"])
        self.dispersion = QComboBox()
        self.dispersion.addItems(["none", "gd3", "gd3bj"])
        self.nproc_spin = QSpinBox()
        self.nproc_spin.setRange(1, 64)
        self.nproc_spin.setValue(8)
        self.mem_input = QLineEdit("16GB")
        self.partition_input = QLineEdit(self._cluster_default_partition())
        self.qos_combo = QComboBox()
        self.qos_combo.addItem("不设置", "")
        self.qos_combo.addItem("low", "low")
        self.qos_combo.addItem("normal", "normal")
        self.qos_combo.addItem("high", "high")
        self.qos_combo.setToolTip("QOS 决定排队优先级与机时费单价；默认沿用计算偏好")
        self.walltime_input = QLineEdit("04:00:00")
        self.title_input = QLineEdit()
        self.extra_route = QLineEdit()
        self.notes_input = QPlainTextEdit()
        self.notes_input.setFixedHeight(50)
        fields = [
            ("方案名称", self.plan_name),
            ("任务类型", self.task_combo),
            ("方法", self.method_input),
            ("基组", self.basis_input),
            ("电荷", self.charge_spin),
            ("多重度", self.multiplicity_spin),
            ("溶剂", self.solvent_combo),
            ("溶剂模型", self.solvent_model),
            ("色散校正", self.dispersion),
            ("核数", self.nproc_spin),
            ("Gaussian 内存", self.mem_input),
            ("分区", self.partition_input),
            ("QOS", self.qos_combo),
            ("时限", self.walltime_input),
            ("标题", self.title_input),
            ("额外 route", self.extra_route),
        ]
        for index, (label, widget) in enumerate(fields):
            row, column = divmod(index, 3)
            grid.addWidget(QLabel(label), row * 2, column)
            grid.addWidget(widget, row * 2 + 1, column)
        grid.addWidget(QLabel("研究问题/假设"), len(fields) // 3 * 2 + 1, 0)
        grid.addWidget(self.notes_input, len(fields) // 3 * 2 + 2, 0, 1, 3)
        form_layout.addWidget(self.method_box)
        form_layout.addStretch(1)
        self.structure_box.toggled.connect(lambda _on: self._sync_form_height())
        self.method_box.toggled.connect(lambda _on: self._sync_form_height())
        self._sync_form_height()

        preview_box = QGroupBox("3 · 输入与脚本预览")
        preview_layout = QVBoxLayout(preview_box)
        raw_row = QHBoxLayout()
        self.raw_mode_label = QLabel("输入模式：表单生成")
        self.raw_mode_label.setStyleSheet("color:#8b949e;")
        raw_row.addWidget(self.raw_mode_label)
        raw_row.addStretch(1)
        self.preflight_button = QPushButton("预检")
        self.preflight_button.setToolTip("重新检查当前方案的输入、脚本与阻断问题")
        self.preflight_button.setEnabled(False)
        self.preflight_button.clicked.connect(self._preflight)
        raw_row.addWidget(self.preflight_button)
        self.add_batch_button = QPushButton("加入到批次")
        self.add_batch_button.setToolTip("把当前方案加入左侧批次")
        self.add_batch_button.setEnabled(False)
        self.add_batch_button.clicked.connect(self._add_current_to_batch)
        raw_row.addWidget(self.add_batch_button)
        self.view_input_button = QPushButton("查看三维结构")
        self.view_input_button.setToolTip("按当前 input.gjf 的坐标显示三维结构")
        self.view_input_button.clicked.connect(self._view_input_structure)
        raw_row.addWidget(self.view_input_button)
        edit_raw = QPushButton("编辑原始输入…")
        edit_raw.setToolTip("直接编辑完整 Gaussian 输入；适用于扫描、限制性优化、赝势、混合基组和 Link1")
        edit_raw.clicked.connect(self._edit_raw_input)
        raw_row.addWidget(edit_raw)
        preview_layout.addLayout(raw_row)
        preview_splitter = QSplitter(Qt.Horizontal)
        self.input_preview = QPlainTextEdit()
        self.input_preview.setReadOnly(True)
        self.input_preview.setPlaceholderText("Gaussian 输入将在这里显示")
        self.script_preview = QPlainTextEdit()
        self.script_preview.setReadOnly(True)
        self.script_preview.setPlaceholderText("Slurm 作业脚本将在这里显示")
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.addWidget(QLabel("input.gjf"))
        left_layout.addWidget(self.input_preview)
        preview_right = QWidget()
        script_layout = QVBoxLayout(preview_right)
        script_layout.setContentsMargins(0, 0, 0, 0)
        script_layout.addWidget(QLabel("run.sbatch"))
        script_layout.addWidget(self.script_preview)
        script_layout.addWidget(QLabel("预检问题"))
        self.issues = QListWidget()
        self.issues.setMaximumHeight(110)
        script_layout.addWidget(self.issues)
        preview_splitter.addWidget(left)
        preview_splitter.addWidget(preview_right)
        preview_layout.addWidget(preview_splitter)
        right_panel_layout.addWidget(preview_box, 3)

        bottom = QHBoxLayout()
        self.status = QLabel("")
        self.status.setStyleSheet("color:#8b949e;")
        self.status.setWordWrap(True)
        bottom.addWidget(self.status, 1)
        right_panel_layout.addLayout(bottom)
        main_splitter.setSizes([260, 1000])

    # -- session ----------------------------------------------------------
    def _sync_form_height(self) -> None:
        """Collapsed sections hug their headers; expanding scrolls inside a cap."""
        layout = self.form_host.layout()
        hint = layout.sizeHint().height() if layout is not None else FORM_HEADER_HEIGHT
        if self.structure_box.isChecked() or self.method_box.isChecked():
            # Grow with the open section, but never take more than 430 px from the preview and
            # never raise the window minimum height (that would push the bottom off screen).
            self.form_scroll.setMinimumHeight(FORM_HEADER_HEIGHT)
            self.form_scroll.setMaximumHeight(min(430, max(160, hint)))
        else:
            height = max(FORM_HEADER_HEIGHT, hint)
            self.form_scroll.setMinimumHeight(height)
            self.form_scroll.setMaximumHeight(height)

    def _cluster_default_partition(self) -> str:
        """Partition for the current cluster, honouring the node-type preference."""
        from .. import billing

        try:
            cluster = self.settings.cluster(self.settings.last_cluster_id)
        except KeyError:
            return "cpu"
        node_type = self.settings.compute_preference.node_type
        if node_type:
            wanted = billing.partition_for(cluster.id, node_type)
            if wanted:
                return wanted
        return cluster.default_partition or "cpu"

    def _default_nproc(self) -> int:
        cap = int(self.settings.compute_preference.max_nproc or 0)
        return min(8, cap) if cap else 8

    def apply_preference_defaults(self, *, force: bool = True) -> None:
        """Prefill the form from the shared compute preference.

        ``force=False`` only re-syncs the limits/hint (used when the active cluster or
        the preference changes while a user-entered plan is loaded, so nothing typed
        is thrown away).
        """
        from .. import billing

        preference = self.settings.compute_preference
        if force and not self.current_plan_id:
            self.partition_input.setText(self._cluster_default_partition())
            self.nproc_spin.setValue(self._default_nproc())
            index = self.qos_combo.findData(preference.qos or "")
            self.qos_combo.blockSignals(True)
            self.qos_combo.setCurrentIndex(index if index >= 0 else 0)
            self.qos_combo.blockSignals(False)
        if preference.max_nproc:
            self.nproc_spin.setMaximum(min(64, max(1, preference.max_nproc)))
        else:
            self.nproc_spin.setMaximum(64)
        self.partition_input.setToolTip(
            f"当前集群默认分区：{self._cluster_default_partition()}"
            f"（节点类型偏好：{billing.NODE_TYPE_LABELS.get(preference.node_type, '未设置')}）"
        )

    def on_context_changed(self) -> None:
        """The top bar switched cluster or the preference changed.

        A loaded plan keeps its own values; an untouched form follows the new
        preference (partition/nproc/QOS).
        """
        self.apply_preference_defaults(force=True)

    def set_service(self, service: WorkflowService) -> None:
        self.service = service
        self.current_plan_id = ""
        self.current_snapshot = ""
        self.current_custom_input = ""
        self._preview_ok = False
        self.raw_mode_label.setText("输入模式：表单生成")
        self.apply_preference_defaults()
        self._refresh_structures()
        self.input_preview.clear()
        self.script_preview.clear()
        self.issues.clear()
        self.refresh_batch()
    def _refresh_structures(self) -> None:
        self._structures = self.service.store.list_structures()
        self.structure_combo.clear()
        for structure in self._structures:
            self.structure_combo.addItem(f"{structure.name}（{structure.formula}）", structure.id)
        if self._structures and not self.plan_name.text():
            self.plan_name.setText(f"{self._structures[-1].name} · 优化 + 频率")

    def _current_structure(self):
        index = self.structure_combo.currentIndex()
        if index < 0 or index >= len(self._structures):
            return None
        return self._structures[index]

    def focus_structure(self, structure_id: str) -> bool:
        index = self.structure_combo.findData(structure_id)
        if index < 0:
            return False
        self.structure_combo.setCurrentIndex(index)
        return True

    def load_plan(self, plan_id: str) -> bool:
        """Load an existing plan revision into the design form and preview it."""
        try:
            plan = self.service.store.get_plan(plan_id)
        except KeyError:
            return False
        self.focus_structure(plan.structure_id)
        options = plan.options
        kind = options.task_kind
        index = self.task_combo.findData(kind)
        if index < 0:
            index = list(TaskKind).index(kind) if kind in list(TaskKind) else 0
        self.task_combo.setCurrentIndex(index)
        self.plan_name.setText(plan.name)
        self.method_input.setText(options.method)
        self.basis_input.setText(options.basis)
        self.charge_spin.setValue(options.charge)
        self.multiplicity_spin.setValue(options.multiplicity)
        self.solvent_combo.setCurrentText(options.solvent or "")
        self.solvent_model.setCurrentText(options.solvent_model)
        self.dispersion.setCurrentText(options.dispersion)
        self.nproc_spin.setValue(options.nproc)
        self.mem_input.setText(options.mem)
        self.partition_input.setText(plan.resources.partition or self._cluster_default_partition())
        qos_index = self.qos_combo.findData(plan.resources.qos or "")
        self.qos_combo.setCurrentIndex(qos_index if qos_index >= 0 else 0)
        self.walltime_input.setText(plan.resources.walltime)
        self.title_input.setText(options.title)
        self.extra_route.setText(options.extra_route)
        self.notes_input.setPlainText(plan.notes)
        self.current_custom_input = options.custom_input
        self.raw_mode_label.setText(
            "输入模式：原始输入（表单方法/基组会被原始 route 覆盖）"
            if self.current_custom_input
            else "输入模式：表单生成"
        )
        self.current_plan_id = plan.id
        try:
            preview = self.service.preview(plan.id)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "载入方案", str(exc))
            return False
        self._apply_preview(preview)
        return True

    def _apply_preview(self, preview) -> None:
        self.current_snapshot = preview.snapshot_hash
        self._preview_ok = preview.ok
        self.input_preview.setPlainText(preview.input_text)
        self.script_preview.setPlainText(preview.script_text)
        self.issues.clear()
        for issue in preview.issues:
            item = QListWidgetItem(f"[{issue.severity.value}] {issue.field or issue.code}：{issue.message}")
            if issue.severity.value == "error":
                item.setForeground(QColor("#ff7b72"))
            elif issue.severity.value == "warning":
                item.setForeground(QColor("#d29922"))
            self.issues.addItem(item)
        self.status.setText(
            f"方案 {self.current_plan_id}；快照 {preview.snapshot_hash[:12]}；"
            f"{'可以提交' if preview.ok else '存在阻断问题'}"
        )
        self._update_action_states()

    def _update_action_states(self) -> None:
        plan_id = self.current_plan_id
        in_batch = bool(plan_id) and plan_id in self.service.batch_plan_ids()
        self.preflight_button.setEnabled(bool(plan_id))
        self.add_batch_button.setEnabled(bool(plan_id) and self._preview_ok and not in_batch)
        if in_batch:
            self.add_batch_button.setToolTip("当前方案已在批次中")
        elif plan_id and not self._preview_ok:
            self.add_batch_button.setToolTip("预检存在阻断问题，不能加入批次")
        else:
            self.add_batch_button.setToolTip("把当前方案加入左侧批次")

    def form_state(self) -> dict[str, object]:
        structure = self._current_structure()
        kind = self.task_combo.currentData()
        if isinstance(kind, TaskKind):
            kind_text = kind.value
        else:
            kind_text = str(kind or "")
        return {
            "structure_id": structure.id if structure else "",
            "structure_name": structure.name if structure else "",
            "plan_id": self.current_plan_id,
            "task_kind": kind_text,
            "method": self.method_input.text().strip(),
            "basis": self.basis_input.text().strip(),
            "charge": self.charge_spin.value(),
            "multiplicity": self.multiplicity_spin.value(),
            "nproc": self.nproc_spin.value(),
            "mem": self.mem_input.text().strip(),
            "partition": self.partition_input.text().strip(),
            "qos": str(self.qos_combo.currentData() or ""),
            "walltime": self.walltime_input.text().strip(),
            "snapshot_hash": self.current_snapshot,
            "batch_plan_ids": self.service.batch_plan_ids(),
            "raw_input": bool(self.current_custom_input),
        }

    # -- structure import -------------------------------------------------
    def _import_structure(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "导入结构", "", "结构文件 (*.xyz *.sdf *.mol *.gjf *.com *.log);;所有文件 (*)"
        )
        if not path:
            return
        try:
            structure = parse_structure(Path(path).read_text(encoding="utf-8", errors="replace"), Path(path).stem)
            added = self.service.add_structure(
                structure.name,
                structure.source_format,
                structure.source_text,
                structure.atoms,
                structure.charge,
                structure.multiplicity,
            )
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "导入失败", str(exc))
            return
        self._refresh_structures()
        index = self.structure_combo.findData(added.id)
        if index >= 0:
            self.structure_combo.setCurrentIndex(index)
        self.status.setText(f"已导入 {added.name}（{added.formula}）")

    def _from_smiles(self) -> None:
        smiles = self.smiles_input.text().strip()
        if not smiles:
            return
        self.status.setText("正在生成 3D 结构…")
        self.bridge.submit(
            asyncio.to_thread(chem.embed_smiles, smiles, smiles),
            on_done=self._smiles_done,
            on_error=lambda exc: QMessageBox.warning(self, "SMILES 失败", str(exc)),
        )

    def _smiles_done(self, embedded) -> None:
        added = self.service.add_structure(
            embedded.name,
            "xyz",
            embedded.xyz_text,
            embedded.atoms,
            embedded.charge,
            embedded.multiplicity,
        )
        self._refresh_structures()
        index = self.structure_combo.findData(added.id)
        if index >= 0:
            self.structure_combo.setCurrentIndex(index)
        self.status.setText(f"已从 SMILES 生成 {added.name}（{added.formula}）")

    def _view_structure(self) -> None:
        structure = self._current_structure()
        if structure is None:
            return
        StructureViewerDialog(structure, self).exec()

    def _view_input_structure(self) -> None:
        """Show the geometry contained in the current input.gjf preview."""
        text = self.input_preview.toPlainText().strip()
        if not text:
            QMessageBox.information(self, "查看三维结构", "还没有输入内容；先生成方案或编辑原始输入。")
            return
        name = self.plan_name.text().strip() or "input.gjf"
        try:
            parsed = parse_structure(text, name)
        except Exception as exc:  # noqa: BLE001 - Z-Matrix or malformed input
            QMessageBox.warning(
                self,
                "无法显示结构",
                f"无法从当前输入中解析笛卡尔坐标：{exc}\n"
                "如果使用的是 Z-Matrix 或外部坐标文件，请先在“编辑原始输入…”里换成笛卡尔坐标。",
            )
            return
        if not parsed.atoms:
            QMessageBox.information(self, "查看三维结构", "当前输入里没有可显示的原子。")
            return
        structure = Structure(
            id="",
            project_id=self.service.store.project.id,
            name=name,
            source_format=parsed.source_format or "gjf",
            source_text=text,
            atoms=parsed.atoms,
            charge=parsed.charge,
            multiplicity=parsed.multiplicity,
            sha256="",
        )
        StructureViewerDialog(structure, self).exec()

    # -- plan -------------------------------------------------------------
    def _options(self, structure) -> tuple[GaussianOptions, ResourceRequest]:
        kind = self.task_combo.currentData() or TaskKind.OPT_FREQ
        if not isinstance(kind, TaskKind):
            kind = TaskKind(kind)
        options = GaussianOptions(
            task_kind=kind,
            method=self.method_input.text().strip() or "B3LYP",
            basis=self.basis_input.text().strip() or "6-31G(d)",
            charge=self.charge_spin.value(),
            multiplicity=self.multiplicity_spin.value(),
            solvent=self.solvent_combo.currentText().strip() or None,
            solvent_model=self.solvent_model.currentText(),
            dispersion=self.dispersion.currentText(),
            nproc=self.nproc_spin.value(),
            mem=self.mem_input.text().strip() or "16GB",
            title=self.title_input.text().strip() or self.plan_name.text().strip(),
            extra_route=self.extra_route.text().strip(),
            custom_input=self.current_custom_input,
        )
        resources = ResourceRequest(
            nproc=self.nproc_spin.value(),
            mem=self.mem_input.text().strip() or "16GB",
            walltime=self.walltime_input.text().strip() or "04:00:00",
            partition=self.partition_input.text().strip() or self._cluster_default_partition(),
            qos=str(self.qos_combo.currentData() or ""),
        )
        return options, resources

    def _edit_raw_input(self) -> None:
        dialog = QDialog(self)
        dialog.setWindowTitle("编辑原始 Gaussian 输入")
        dialog.resize(900, 680)
        layout = QVBoxLayout(dialog)
        hint = QLabel(
            "这里的内容会原样作为 input.gjf 提交。可写扫描、限制性优化、gen/genecp、混合基组、"
            "自定义基组、Link1 等高级设置。留空并应用可恢复为表单生成模式。"
        )
        hint.setWordWrap(True)
        layout.addWidget(hint)
        editor = QPlainTextEdit()
        editor.setLineWrapMode(QPlainTextEdit.NoWrap)
        editor.setPlainText(self.current_custom_input or self.input_preview.toPlainText())
        layout.addWidget(editor, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText("应用并生成方案")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() != QDialog.Accepted:
            return
        text = normalise_custom_input(editor.toPlainText())
        self.current_custom_input = text
        self.raw_mode_label.setText(
            "输入模式：原始输入（表单方法/基组会被原始 route 覆盖）"
            if text
            else "输入模式：表单生成"
        )
        self._generate()

    def _generate(self) -> bool:
        """Create or revise the plan from the form above and show its preview."""
        structure = self._current_structure()
        if structure is None:
            QMessageBox.information(self, "缺少结构", "请先导入或从 SMILES 生成结构。")
            return False
        name = self.plan_name.text().strip() or f"{structure.name} · {self.task_combo.currentText()}"
        options, resources = self._options(structure)
        previous_plan_id = self.current_plan_id
        try:
            if self.current_plan_id:
                plan = self.service.revise_plan(
                    self.current_plan_id,
                    name=name,
                    structure_id=structure.id,
                    options=options,
                    resources=resources,
                    cluster_id=self.settings.last_cluster_id,
                    username=self.settings.remembered_username,
                    notes=self.notes_input.toPlainText(),
                )
            else:
                plan = self.service.create_plan(
                    name=name,
                    structure_id=structure.id,
                    options=options,
                    resources=resources,
                    username=self.settings.remembered_username,
                    notes=self.notes_input.toPlainText(),
                )
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "无法创建方案", str(exc))
            return False
        self.current_plan_id = plan.id
        try:
            preview = self.service.preview(plan.id)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "预检失败", str(exc))
            return False
        self._apply_preview(preview)
        # A revised revision replaces its predecessor in the batch so the queue never
        # keeps a superseded input hidden behind the form.
        moved_in_batch = (
            previous_plan_id
            and previous_plan_id != plan.id
            and previous_plan_id in self.service.batch_plan_ids()
        )
        if moved_in_batch:
            self.service.remove_from_batch(previous_plan_id)
            if preview.ok:
                try:
                    self.service.add_to_batch(plan.id)
                except Exception as exc:  # noqa: BLE001 - shown in the status line
                    self.status.setText(f"方案已更新，但批次同步失败：{exc}")
                else:
                    self.status.setText(
                        f"方案 {plan.name} 第 {plan.revision} 版已生成，并已在批次中；"
                        f"快照 {preview.snapshot_hash[:12]}。"
                    )
        else:
            self.status.setText(
                f"方案 {plan.name} 第 {plan.revision} 版已生成；"
                f"快照 {preview.snapshot_hash[:12]}；"
                f"{'可以加入批次' if preview.ok else '存在阻断问题，未加入批次'}。"
            )
        self.refresh_batch(self.current_plan_id)
        return preview.ok

    def _preflight(self) -> bool:
        """Re-run the checks for the current plan without touching the form."""
        if not self.current_plan_id:
            QMessageBox.information(self, "预检", "请先在上方表单填写并点击“生成方案”。")
            return False
        try:
            preview = self.service.preview(self.current_plan_id)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "预检失败", str(exc))
            return False
        self._apply_preview(preview)
        blockers = [issue.message for issue in preview.issues if issue.severity.value == "error"]
        self.status.setText(
            f"预检通过；快照 {preview.snapshot_hash[:12]}。"
            if preview.ok
            else "预检未通过：" + "；".join(blockers[:3])
        )
        self.refresh_batch(self.current_plan_id)
        return preview.ok

    def _add_current_to_batch(self) -> bool:
        if not self.current_plan_id:
            QMessageBox.information(self, "加入批次", "请先在上方表单填写并点击“生成方案”。")
            return False
        try:
            preview = self.service.add_to_batch(self.current_plan_id)
        except Exception as exc:  # noqa: BLE001 - preview issues are shown in the list
            self.status.setText(f"未加入批次：{exc}")
            QMessageBox.warning(self, "加入批次", str(exc))
            return False
        self._apply_preview(preview)
        plan = self.service.store.get_plan(self.current_plan_id)
        self.status.setText(f"已加入批次：{plan.name} 第 {plan.revision} 版。")
        self.refresh_batch(self.current_plan_id)
        return True

    def refresh_batch(self, select_id: str = "") -> None:
        selected = self.batch_list.currentItem()
        selected_id = select_id or (selected.data(Qt.UserRole) if selected is not None else "")
        self.batch_list.blockSignals(True)
        self.batch_list.clear()
        plan_ids = self.service.batch_plan_ids()
        for plan_id in plan_ids:
            try:
                plan = self.service.store.get_plan(plan_id)
            except KeyError:
                continue
            item = QListWidgetItem(
                f"{plan.name} · 第 {plan.revision} 版 · {plan.options.method}/{plan.options.basis}"
            )
            item.setData(Qt.UserRole, plan_id)
            item.setToolTip(f"快照 {plan.snapshot_hash[:12]}；点击在右侧查看")
            self.batch_list.addItem(item)
            if plan_id == selected_id:
                self.batch_list.setCurrentItem(item)
        self.batch_list.blockSignals(False)
        self.batch_summary.setText(
            f"{len(plan_ids)} 个计算实验等待提交" if plan_ids else "尚未加入计算实验"
        )
        self.submit_batch_button.setEnabled(bool(plan_ids))
        self._update_action_states()

    def _show_batch_plan(self, item: QListWidgetItem) -> None:
        plan_id = item.data(Qt.UserRole)
        if plan_id and self.load_plan(plan_id):
            plan = self.service.store.get_plan(plan_id)
            self.status.setText(f"正在查看批次中的 {plan.name}（第 {plan.revision} 版）")

    def _remove_selected_batch(self) -> None:
        item = self.batch_list.currentItem()
        if item is None:
            QMessageBox.information(self, "批次", "请先选择要删除的计算实验。")
            return
        self.service.remove_from_batch(item.data(Qt.UserRole))
        self.refresh_batch()

    def _clear_batch(self) -> None:
        if not self.service.batch_plan_ids():
            return
        if QMessageBox.question(self, "清空批次", "从批次中移除全部计算实验？方案本身不会删除。") != QMessageBox.Yes:
            return
        self.service.clear_batch()
        self.refresh_batch()

    def _submit_batch(self) -> None:
        plan_ids = self.service.batch_plan_ids()
        if not plan_ids:
            QMessageBox.information(self, "批次", "批次为空。请先生成方案并预检。")
            return
        self.submit_batch_button.setEnabled(False)
        self.status.setText(f"正在批准并提交 {len(plan_ids)} 个方案…")
        self.bridge.submit(
            self.service.submit_batch(),
            on_done=self._batch_done,
            on_error=self._batch_failed,
        )

    def _batch_failed(self, exc: BaseException) -> None:
        self.refresh_batch()
        QMessageBox.warning(self, "批次失败", str(exc))

    def _batch_done(self, results: list[dict]) -> None:
        ok = [r for r in results if "run" in r]
        failed = [r for r in results if "error" in r]
        self.refresh_batch()
        self.status.setText(f"批次完成：{len(ok)} 成功，{len(failed)} 失败")
        if failed:
            QMessageBox.warning(
                self,
                "部分失败",
                "\n".join(f"{r.get('name') or r['plan_id']}：{r['error']}" for r in failed),
            )
        for result in ok:
            self.submitted.emit(result["run"])
