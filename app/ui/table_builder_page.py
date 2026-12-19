from __future__ import annotations

from pathlib import Path
from typing import Any, List

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.core.application import ApplicationContext
from app.infrastructure.filesystem.shell_open import reveal_in_file_manager
from app.reporting.table_builder import (
    TableBuilderConfig,
    build_custom_table,
    export_custom_table_csv,
    export_custom_table_excel,
)


class TableBuilderPage(QWidget):
    def __init__(self, ctx: ApplicationContext, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self._headers: List[str] = []
        self._rows: List[List[Any]] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 12)
        root.setSpacing(8)

        top = QHBoxLayout()
        t_col = QVBoxLayout()
        t_col.setSpacing(1)
        t = QLabel("Table Builder")
        t.setProperty("class", "PageTitle")
        self.mode_lbl = QLabel("Select genomes and proteins to auto-generate a custom publication table.")
        self.mode_lbl.setProperty("class", "PageSubtitle")
        t_col.addWidget(t)
        t_col.addWidget(self.mode_lbl)
        top.addLayout(t_col, 1)

        btn_csv = QPushButton("Export CSV")
        btn_csv.setProperty("class", "SecondaryBtn")
        btn_csv.clicked.connect(self._export_csv)
        btn_xlsx = QPushButton("Export Excel (.xlsx)")
        btn_xlsx.setProperty("class", "SuccessBtn")
        btn_xlsx.clicked.connect(self._export_xlsx)
        top.addWidget(btn_csv)
        top.addWidget(btn_xlsx)
        root.addLayout(top)

        splitter = QSplitter(Qt.Horizontal)

        # Left Configuration Panel
        cfg_panel = QFrame()
        cfg_panel.setProperty("class", "Card")
        cfg_panel.setMaximumWidth(310)
        cl = QVBoxLayout(cfg_panel)
        cl.setSpacing(8)

        g_bar = QHBoxLayout()
        g_bar.addWidget(QLabel("1. Select Genomes"))
        btn_g_all = QPushButton("All")
        btn_g_all.setProperty("class", "SecondaryBtn")
        btn_g_all.clicked.connect(lambda: self._check_all(self.genome_list, True))
        btn_g_none = QPushButton("None")
        btn_g_none.setProperty("class", "SecondaryBtn")
        btn_g_none.clicked.connect(lambda: self._check_all(self.genome_list, False))
        g_bar.addStretch()
        g_bar.addWidget(btn_g_all)
        g_bar.addWidget(btn_g_none)
        cl.addLayout(g_bar)

        self.genome_list = QListWidget()
        self.genome_list.setMaximumHeight(140)
        self.genome_list.itemChanged.connect(self.rebuild_preview)
        cl.addWidget(self.genome_list)

        cl.addWidget(QLabel("2. Metadata Columns"))
        self.chk_ncbi_id = QCheckBox("NCBI ID / Accession"); self.chk_ncbi_id.setChecked(True)
        self.chk_db = QCheckBox("Database (RefSeq/GenBank)"); self.chk_db.setChecked(True)
        self.chk_org = QCheckBox("Organism Name"); self.chk_org.setChecked(True)
        self.chk_taxid = QCheckBox("Taxonomy ID")
        self.chk_level = QCheckBox("Assembly Level"); self.chk_level.setChecked(True)
        self.chk_size = QCheckBox("Genome Size")
        self.chk_date = QCheckBox("Access Date")
        for chk in (self.chk_ncbi_id, self.chk_db, self.chk_org, self.chk_taxid, self.chk_level, self.chk_size, self.chk_date):
            chk.toggled.connect(self.rebuild_preview)
            cl.addWidget(chk)

        cl.addWidget(QLabel("3. Protein Columns"))
        self.family_list = QListWidget()
        self.family_list.setMaximumHeight(110)
        self.family_list.itemChanged.connect(self.rebuild_preview)
        cl.addWidget(self.family_list)

        cl.addWidget(QLabel("Cell Value:"))
        self.val_mode = QComboBox()
        self.val_mode.addItems(["WP_ Accession", "Protein Name", "Both (Name [WP_])", "Present / Absent"])
        self.val_mode.currentIndexChanged.connect(self.rebuild_preview)
        cl.addWidget(self.val_mode)

        cl.addWidget(QLabel("Multi-Protein Layout:"))
        self.multi_mode = QComboBox()
        self.multi_mode.addItems(["Separate Columns per Protein", "Copies + '/' Separated WP_ IDs"])
        self.multi_mode.currentIndexChanged.connect(self.rebuild_preview)
        cl.addWidget(self.multi_mode)
        cl.addStretch()

        splitter.addWidget(cfg_panel)

        # Right Live Table Preview
        self.preview_table = QTableWidget(0, 0)
        self.preview_table.verticalHeader().setVisible(False)
        self.preview_table.verticalHeader().setDefaultSectionSize(25)
        self.preview_table.setAlternatingRowColors(True)
        self.preview_table.setEditTriggers(QTableWidget.NoEditTriggers)
        splitter.addWidget(self.preview_table)
        splitter.setSizes([290, 760])
        root.addWidget(splitter, 1)

    def load_selection(self, preselected_assembly_ids: List[int] | None = None) -> None:
        pid = self.ctx.project_service.active_project_id
        if not pid:
            return
        asms = self.ctx.repo.list_assemblies(pid)
        pre_set = set(preselected_assembly_ids) if preselected_assembly_ids else {a.id for a in asms if a.id is not None}

        self.genome_list.blockSignals(True)
        self.genome_list.clear()
        for a in asms:
            it = QListWidgetItem(f"{a.organism_name or a.primary_accession} ({a.primary_accession}) [{a.db_source}]")
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked if a.id in pre_set else Qt.Unchecked)
            it.setData(Qt.UserRole, a.id)
            self.genome_list.addItem(it)
        self.genome_list.blockSignals(False)

        fams = self.ctx.repo.list_protein_families(pid)
        self.family_list.blockSignals(True)
        self.family_list.clear()
        for f in fams:
            it = QListWidgetItem(f.name)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked)
            self.family_list.addItem(it)
        self.family_list.blockSignals(False)
        self.rebuild_preview()

    def refresh(self) -> None:
        if self.genome_list.count() == 0:
            self.load_selection()
        else:
            self.rebuild_preview()

    def _check_all(self, lw: QListWidget, checked: bool) -> None:
        lw.blockSignals(True)
        state = Qt.Checked if checked else Qt.Unchecked
        for i in range(lw.count()):
            lw.item(i).setCheckState(state)
        lw.blockSignals(False)
        self.rebuild_preview()

    def rebuild_preview(self) -> None:
        pid = self.ctx.project_service.active_project_id
        if not pid:
            return
        asm_ids = [
            int(self.genome_list.item(i).data(Qt.UserRole))
            for i in range(self.genome_list.count())
            if self.genome_list.item(i).checkState() == Qt.Checked
        ]
        fam_names = [
            self.family_list.item(i).text()
            for i in range(self.family_list.count())
            if self.family_list.item(i).checkState() == Qt.Checked
        ]
        val_modes = ["wp_accession", "protein_name", "both", "presence"]
        multi_modes = ["separate", "copies_slash"]

        cfg = TableBuilderConfig(
            assembly_ids=asm_ids,
            family_names=fam_names,
            include_ncbi_id=self.chk_ncbi_id.isChecked(),
            include_db_source=self.chk_db.isChecked(),
            include_organism=self.chk_org.isChecked(),
            include_taxid=self.chk_taxid.isChecked(),
            include_level=self.chk_level.isChecked(),
            include_genome_size=self.chk_size.isChecked(),
            include_access_date=self.chk_date.isChecked(),
            protein_value_mode=val_modes[self.val_mode.currentIndex()],
            multi_protein_mode=multi_modes[self.multi_mode.currentIndex()],
        )

        if not asm_ids:
            self._headers, self._rows = [], []
            self.preview_table.setRowCount(0)
            self.preview_table.setColumnCount(0)
            self.mode_lbl.setText("Check at least one genome on the left to build your table.")
            return

        mode, headers, rows = build_custom_table(self.ctx.repo, pid, cfg)
        self._headers, self._rows = headers, rows
        mode_desc = "Single-Genome Mode (Protein Rows)" if mode == "single_genome" else f"Multi-Genome Mode ({len(asm_ids)} Genomes × {len(headers)} Columns)"
        self.mode_lbl.setText(mode_desc)

        self.preview_table.setColumnCount(len(headers))
        self.preview_table.setHorizontalHeaderLabels(headers)
        self.preview_table.setRowCount(len(rows))
        for r_i, row in enumerate(rows):
            for c_i, val in enumerate(row):
                self.preview_table.setItem(r_i, c_i, QTableWidgetItem(str(val)))
        self.preview_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        if len(headers) > 0:
            self.preview_table.horizontalHeader().setStretchLastSection(True)

    def _export_csv(self) -> None:
        if not self._headers:
            return
        out, _ = QFileDialog.getSaveFileName(
            self, "Export Table CSV", str(Path(self.ctx.config.reports_dir) / "Custom_Genome_Table.csv"), "CSV (*.csv)"
        )
        if out:
            export_custom_table_csv(self._headers, self._rows, Path(out))
            self._notify_saved(out)

    def _export_xlsx(self) -> None:
        if not self._headers:
            return
        out, _ = QFileDialog.getSaveFileName(
            self, "Export Table Excel", str(Path(self.ctx.config.reports_dir) / "Custom_Genome_Table.xlsx"), "Excel (*.xlsx)"
        )
        if out:
            export_custom_table_excel(self._headers, self._rows, Path(out))
            self._notify_saved(out)

    def _notify_saved(self, path: str) -> None:
        box = QMessageBox(self)
        box.setWindowTitle("Table Exported")
        box.setText(f"Custom table saved to:\n{path}")
        btn = box.addButton("Show in Folder", QMessageBox.ActionRole)
        box.addButton(QMessageBox.Ok)
        box.exec()
        if box.clickedButton() == btn:
            reveal_in_file_manager(path)
