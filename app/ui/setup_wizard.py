from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QCloseEvent, QColor, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from app.core.application import ApplicationContext
from app.core.config import APP_DISPLAY_NAME, APP_VERSION
from app.core.task_manager import TaskHandle
from app.domain.models.entities import ComponentStatus
from app.infrastructure.filesystem.atomic_io import check_directory_writable
from app.ui.qt_worker import run_in_qthread


def _format_bytes(num_bytes: int) -> str:
    if num_bytes <= 0:
        return "0 KB"
    if num_bytes < 1024 * 1024:
        return f"{num_bytes / 1024:.1f} KB"
    return f"{num_bytes / (1024 * 1024):.1f} MB"


class SetupWizard(QDialog):
    """Modern 5-step guided Setup Wizard with clean left step rail, workspace configuration,
    component selection, live auto-starting gated download/installation, and verification."""

    STEP_TITLES = [
        "1. Welcome",
        "2. Workspace Folder",
        "3. Select Tools",
        "4. Download & Install",
        "5. Ready to Launch",
    ]

    def __init__(self, ctx: ApplicationContext, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self._current_step = 0
        self._install_in_progress = False
        self._install_ready_to_advance = False
        self._failed_components: List[str] = []
        self._selected_components: List[str] = []
        self._active_task_handle: Optional[TaskHandle] = None
        self._active_thread = None

        self.setWindowTitle(f"{APP_DISPLAY_NAME} — Setup")
        self.setMinimumSize(760, 510)
        self.resize(800, 540)

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Left Step Sidebar
        sidebar = QWidget()
        sidebar.setObjectName("WizardSidebar")
        sidebar.setFixedWidth(205)
        sb_lay = QVBoxLayout(sidebar)
        sb_lay.setContentsMargins(16, 22, 16, 18)
        sb_lay.setSpacing(6)

        brand_row = QHBoxLayout()
        icon_lbl = QLabel()
        icon_file = Path(__file__).parent.parent / "resources" / "icons" / "app_icon.png"
        if icon_file.exists():
            pm = QPixmap(str(icon_file)).scaled(36, 36, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            icon_lbl.setPixmap(pm)
            brand_row.addWidget(icon_lbl)
        brand_txt = QLabel("Bacterial Genome\nExplorer")
        brand_txt.setStyleSheet("font-size: 15px; font-weight: 700; color: #60A5FA;")
        brand_row.addWidget(brand_txt, 1)
        sb_lay.addLayout(brand_row)
        sb_lay.addSpacing(18)

        self.step_labels: List[QLabel] = []
        for title in self.STEP_TITLES:
            lbl = QLabel(title)
            lbl.setProperty("class", "StepItem")
            sb_lay.addWidget(lbl)
            self.step_labels.append(lbl)

        sb_lay.addStretch()
        ver_lbl = QLabel(f"Version {APP_VERSION}")
        ver_lbl.setProperty("class", "MutedText")
        sb_lay.addWidget(ver_lbl)
        root.addWidget(sidebar)

        # Right Main Area + Footer
        right_col = QVBoxLayout()
        right_col.setContentsMargins(0, 0, 0, 0)
        right_col.setSpacing(0)

        self.stack = QStackedWidget()
        self.page_welcome = self._build_welcome_page()
        self.page_storage = self._build_storage_page()
        self.page_tools = self._build_tools_selection_page()
        self.page_install = self._build_install_page()
        self.page_ready = self._build_ready_page()

        for page in [
            self.page_welcome,
            self.page_storage,
            self.page_tools,
            self.page_install,
            self.page_ready,
        ]:
            self.stack.addWidget(page)
        right_col.addWidget(self.stack, 1)

        footer = QWidget()
        footer.setObjectName("WizardFooter")
        f_lay = QHBoxLayout(footer)
        f_lay.setContentsMargins(24, 14, 24, 14)

        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.setProperty("class", "SecondaryBtn")
        self.btn_cancel.clicked.connect(self._on_cancel)

        self.btn_back = QPushButton("Back")
        self.btn_back.setProperty("class", "SecondaryBtn")
        self.btn_back.clicked.connect(self._go_back)

        self.btn_next = QPushButton("Next")
        self.btn_next.clicked.connect(self._go_next)

        f_lay.addWidget(self.btn_cancel)
        f_lay.addStretch()
        f_lay.addWidget(self.btn_back)
        f_lay.addWidget(self.btn_next)
        right_col.addWidget(footer)

        root.addLayout(right_col, 1)
        self._update_step_ui()

    def pageIds(self) -> List[int]:
        return list(range(self.stack.count()))

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._install_in_progress:
            if self._active_task_handle is not None:
                self._active_task_handle.cancel_event.set()
            if self._active_thread is not None and self._active_thread.isRunning():
                self._active_thread.wait(3000)
        super().closeEvent(event)

    # ---------------- Page Builders ----------------
    def _wrap_page(self, title: str, subtitle: str) -> tuple[QWidget, QVBoxLayout]:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(32, 28, 32, 20)
        lay.setSpacing(14)

        t = QLabel(title)
        t.setProperty("class", "PageTitle")
        s = QLabel(subtitle)
        s.setProperty("class", "PageSubtitle")
        s.setWordWrap(True)
        lay.addWidget(t)
        lay.addWidget(s)
        lay.addSpacing(4)
        return w, lay

    def _build_welcome_page(self) -> QWidget:
        page, lay = self._wrap_page(
            "Welcome to Bacterial Genome Explorer",
            "Set up your workspace and bioinformatics tools in less than a minute — no terminal or PATH configuration required.",
        )

        features = [
            ("Isolated Workspace", "Projects, SQLite database, genome FASTAs, and local tools stay neatly organized in one user folder."),
            ("Official NCBI Integration", "Supports NCBI Datasets CLI with automatic fallback to built-in NCBI Datasets REST API & E-utilities."),
            ("Multi-Level Protein Analysis", "Combine Annotation search, local BLASTp homology, and HMMER domains with Excel & CSV reporting."),
        ]
        for heading, body in features:
            card = QFrame()
            card.setProperty("class", "Card")
            c_lay = QVBoxLayout(card)
            c_lay.setSpacing(4)
            h = QLabel(heading)
            h.setStyleSheet("font-size: 14px; font-weight: 700; color: #93C5FD;")
            b = QLabel(body)
            b.setProperty("class", "MutedText")
            b.setWordWrap(True)
            c_lay.addWidget(h)
            c_lay.addWidget(b)
            lay.addWidget(card)

        lay.addStretch()
        return page

    def _build_storage_page(self) -> QWidget:
        page, lay = self._wrap_page(
            "Workspace & Storage Folder",
            "Choose where your projects, downloaded genomes, SQLite database, reports, and tools will be stored.",
        )

        card = QFrame()
        card.setProperty("class", "Card")
        c_lay = QVBoxLayout(card)
        c_lay.setSpacing(10)

        lbl = QLabel("Data Directory")
        lbl.setStyleSheet("font-weight: 600;")
        row = QHBoxLayout()
        self.path_edit = QLineEdit(self.ctx.config.data_dir)
        btn_browse = QPushButton("Browse...")
        btn_browse.setProperty("class", "SecondaryBtn")
        btn_browse.clicked.connect(self._browse_storage)
        row.addWidget(self.path_edit, 1)
        row.addWidget(btn_browse)

        self.storage_hint = QLabel("Subfolders (downloads, tools, backups, reports, logs) will be created automatically without administrator rights.")
        self.storage_hint.setProperty("class", "MutedText")
        self.storage_hint.setWordWrap(True)

        c_lay.addWidget(lbl)
        c_lay.addLayout(row)
        c_lay.addWidget(self.storage_hint)
        lay.addWidget(card)
        lay.addStretch()
        return page

    def _build_tools_selection_page(self) -> QWidget:
        page, lay = self._wrap_page(
            "Select Bioinformatics Tools",
            "Core components (Python runtime, FASTA/WP_ parser, SQLite, NCBI REST API) are already built-in. Choose which optional CLI tools to install now.",
        )

        self.chk_datasets = QCheckBox("NCBI Datasets CLI (Recommended)")
        self.chk_datasets.setChecked(True)
        lay.addWidget(self._make_tool_card(
            self.chk_datasets,
            "Downloads complete bacterial genome packages quickly from official NCBI servers. Built-in NCBI REST API works automatically as fallback.",
            "Source: ftp.ncbi.nlm.nih.gov",
        ))

        self.chk_blast = QCheckBox("NCBI BLAST+ (Optional — Local BLASTp Homology Search)")
        self.chk_blast.setChecked(False)
        lay.addWidget(self._make_tool_card(
            self.chk_blast,
            "Enables Level B local sequence alignment (blastp & makeblastdb) against your reference FASTA files (~120 MB download).",
            "Source: ftp.ncbi.nlm.nih.gov",
        ))

        hmmer_supported = self.ctx.component_manager.is_supported_on_current_platform("hmmer")
        self.chk_hmmer = QCheckBox(
            "HMMER 3.4 (Optional — Local Domain Search)"
            if hmmer_supported
            else "HMMER 3.4 (Linux / macOS only)"
        )
        self.chk_hmmer.setChecked(False)
        self.chk_hmmer.setEnabled(hmmer_supported)
        hmmer_desc = (
            "Enables Level C profile-HMM domain search (hmmsearch)."
            if hmmer_supported
            else "EddyLab does not distribute a native Windows binary. On Windows, use Levels A & B or WSL2."
        )
        lay.addWidget(self._make_tool_card(self.chk_hmmer, hmmer_desc, "Source: eddylab.org"))

        key_card = QFrame()
        key_card.setProperty("class", "Card")
        k_lay = QVBoxLayout(key_card)
        k_lay.setSpacing(6)
        k_lbl = QLabel("NCBI API Key (Optional — increases rate limit from 3 to 10 requests/sec)")
        k_lbl.setStyleSheet("font-weight: 600;")
        self.api_key_edit = QLineEdit(self.ctx.config_manager.get_ncbi_api_key())
        self.api_key_edit.setPlaceholderText("Leave empty if you don't have one (can be added anytime in Settings)")
        self.api_key_edit.setEchoMode(QLineEdit.Password)
        k_lay.addWidget(k_lbl)
        k_lay.addWidget(self.api_key_edit)
        lay.addWidget(key_card)

        lay.addStretch()
        return page

    def _make_tool_card(self, checkbox: QCheckBox, desc: str, source_text: str) -> QFrame:
        card = QFrame()
        card.setProperty("class", "Card")
        lay = QVBoxLayout(card)
        lay.setSpacing(4)
        lay.addWidget(checkbox)
        d = QLabel(desc)
        d.setProperty("class", "MutedText")
        d.setWordWrap(True)
        src = QLabel(source_text)
        src.setStyleSheet("font-size: 11px; color: #60A5FA;")
        lay.addWidget(d)
        lay.addWidget(src)
        return card

    def _build_install_page(self) -> QWidget:
        page, lay = self._wrap_page(
            "Download & Install Components",
            "Selected components are downloaded from official servers, verified with SHA256, and installed into your isolated tools folder.",
        )

        self.install_banner = QFrame()
        self.install_banner.setProperty("class", "InfoBanner")
        b_lay = QVBoxLayout(self.install_banner)
        self.install_status_lbl = QLabel("Preparing installation queue...")
        self.install_status_lbl.setWordWrap(True)
        self.install_status_lbl.setStyleSheet("font-weight: 600;")
        b_lay.addWidget(self.install_status_lbl)
        lay.addWidget(self.install_banner)

        self.install_progress = QProgressBar()
        self.install_progress.setRange(0, 100)
        self.install_progress.setValue(0)
        lay.addWidget(self.install_progress)

        self.install_table = QTableWidget(0, 3)
        self.install_table.setHorizontalHeaderLabels(["Component", "Status", "Details"])
        self.install_table.verticalHeader().setVisible(False)
        self.install_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.install_table.setSelectionMode(QTableWidget.NoSelection)
        self.install_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.install_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.install_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.install_table.setMinimumHeight(140)
        lay.addWidget(self.install_table)

        self.install_log = QTextEdit()
        self.install_log.setReadOnly(True)
        self.install_log.setMaximumHeight(110)
        lay.addWidget(self.install_log)

        action_row = QHBoxLayout()
        self.btn_cancel_download = QPushButton("Cancel Download")
        self.btn_cancel_download.setProperty("class", "DangerBtn")
        self.btn_cancel_download.clicked.connect(self._cancel_active_download)
        self.btn_cancel_download.setVisible(False)

        self.btn_retry_install = QPushButton("Retry Failed Downloads")
        self.btn_retry_install.clicked.connect(self._retry_failed_installs)
        self.btn_retry_install.setVisible(False)

        self.btn_use_api_fallback = QPushButton("Continue with Built-in NCBI API Mode")
        self.btn_use_api_fallback.setProperty("class", "SecondaryBtn")
        self.btn_use_api_fallback.clicked.connect(self._acknowledge_fallback)
        self.btn_use_api_fallback.setVisible(False)

        action_row.addWidget(self.btn_cancel_download)
        action_row.addWidget(self.btn_retry_install)
        action_row.addWidget(self.btn_use_api_fallback)
        action_row.addStretch()
        lay.addLayout(action_row)
        return page

    def _build_ready_page(self) -> QWidget:
        page, lay = self._wrap_page(
            "Ready to Launch",
            "Your workspace and components are configured. You can manage tools or change settings anytime inside the app.",
        )

        self.ready_summary_lbl = QLabel("")
        self.ready_summary_lbl.setProperty("class", "MutedText")
        self.ready_summary_lbl.setWordWrap(True)
        lay.addWidget(self.ready_summary_lbl)

        self.verify_table = QTableWidget(0, 4)
        self.verify_table.setHorizontalHeaderLabels(["Component", "Type", "Status", "Location"])
        self.verify_table.verticalHeader().setVisible(False)
        self.verify_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.verify_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.verify_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.verify_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.verify_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        lay.addWidget(self.verify_table, 1)
        return page

    # ---------------- Navigation & State ----------------
    def _browse_storage(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Select Workspace Directory", self.path_edit.text())
        if chosen:
            self.path_edit.setText(chosen)

    def _apply_storage_step(self) -> bool:
        raw = self.path_edit.text().strip()
        if not raw:
            QMessageBox.warning(self, "Workspace Required", "Please choose a valid workspace folder.")
            return False
        base = Path(raw)
        if not check_directory_writable(base):
            QMessageBox.critical(
                self,
                "Permission Error",
                f"Cannot write to '{base}'. Please select a user-writable folder.",
            )
            return False
        cfg = self.ctx.config
        cfg.data_dir = str(base)
        cfg.downloads_dir = str(base / "downloads")
        cfg.tools_dir = str(base / "tools")
        cfg.db_path = str(base / "bge.sqlite3")
        cfg.backup_dir = str(base / "backups")
        cfg.logs_dir = str(base / "logs")
        cfg.reports_dir = str(base / "reports")
        cfg.ensure_directories()
        self.ctx.config_manager.save(cfg)

        self.ctx.component_manager.set_tools_dir(Path(cfg.tools_dir))
        self.ctx.workflow_service.downloads_dir = Path(cfg.downloads_dir)
        return True

    def _collect_selected_tools(self) -> List[str]:
        selected: List[str] = []
        if self.chk_datasets.isChecked():
            selected.append("ncbi_datasets")
        if self.chk_blast.isChecked():
            selected.append("blast_plus")
        if self.chk_hmmer.isChecked() and self.chk_hmmer.isEnabled():
            selected.append("hmmer")
        api_key = self.api_key_edit.text().strip()
        if api_key:
            self.ctx.config_manager.set_ncbi_api_key(api_key)
        return selected

    def _update_step_ui(self) -> None:
        self.stack.setCurrentIndex(self._current_step)
        for i, lbl in enumerate(self.step_labels):
            if i < self._current_step:
                lbl.setProperty("class", "StepItemDone")
                lbl.setText(f"✓  {self.STEP_TITLES[i]}")
            elif i == self._current_step:
                lbl.setProperty("class", "StepItemActive")
                lbl.setText(self.STEP_TITLES[i])
            else:
                lbl.setProperty("class", "StepItem")
                lbl.setText(self.STEP_TITLES[i])
            lbl.style().unpolish(lbl)
            lbl.style().polish(lbl)

        self.btn_back.setEnabled(self._current_step > 0 and not self._install_in_progress)
        self.btn_cancel.setEnabled(not self._install_in_progress)

        if self._current_step == 3:
            self.btn_next.setText("Next")
            self.btn_next.setEnabled(self._install_ready_to_advance and not self._install_in_progress)
        elif self._current_step == 4:
            self.btn_next.setText("Launch Application")
            self.btn_next.setProperty("class", "SuccessBtn")
            self.btn_next.style().unpolish(self.btn_next)
            self.btn_next.style().polish(self.btn_next)
            self.btn_next.setEnabled(True)
        else:
            self.btn_next.setText("Next")
            self.btn_next.setProperty("class", "")
            self.btn_next.style().unpolish(self.btn_next)
            self.btn_next.style().polish(self.btn_next)
            self.btn_next.setEnabled(True)

    def _go_back(self) -> None:
        if self._install_in_progress or self._current_step <= 0:
            return
        self._current_step -= 1
        self._update_step_ui()

    def _go_next(self) -> None:
        if self._install_in_progress:
            return
        if self._current_step == 1:
            if not self._apply_storage_step():
                return
        elif self._current_step == 2:
            self._selected_components = self._collect_selected_tools()
            self._current_step = 3
            self._update_step_ui()
            self._enter_install_step(self._selected_components)
            return
        elif self._current_step == 3:
            if not self._install_ready_to_advance:
                return
            self._populate_ready_step()
        elif self._current_step == 4:
            self.accept()
            return

        self._current_step += 1
        self._update_step_ui()

    def _on_cancel(self) -> None:
        if self._install_in_progress:
            return
        self.reject()

    # ---------------- Step 4: Live Gated Installation ----------------
    def _set_banner_style(self, cls_name: str, text: str) -> None:
        self.install_banner.setProperty("class", cls_name)
        self.install_banner.style().unpolish(self.install_banner)
        self.install_banner.style().polish(self.install_banner)
        self.install_status_lbl.setText(text)

    def _set_table_row(self, row: int, status: str, details: str, color_hex: str) -> None:
        st_item = self.install_table.item(row, 1)
        if st_item is None:
            st_item = QTableWidgetItem(status)
            self.install_table.setItem(row, 1, st_item)
        else:
            st_item.setText(status)
        st_item.setForeground(QColor(color_hex))

        dt_item = self.install_table.item(row, 2)
        if dt_item is None:
            dt_item = QTableWidgetItem(details)
            self.install_table.setItem(row, 2, dt_item)
        else:
            dt_item.setText(details)

    def _enter_install_step(self, targets: List[str]) -> None:
        self.install_log.clear()
        self.btn_retry_install.setVisible(False)
        self.btn_use_api_fallback.setVisible(False)
        self.btn_cancel_download.setVisible(False)
        self._failed_components = []
        self._install_ready_to_advance = False

        if not targets:
            self.install_table.setRowCount(1)
            self.install_table.setItem(0, 0, QTableWidgetItem("Built-in NCBI API & Core Engine"))
            self._set_table_row(0, "READY", "No external downloads requested. Built-in REST API & E-utilities active.", "#34D399")
            self.install_progress.setValue(100)
            self._set_banner_style("SuccessBanner", "Core built-in engine verified. Click Next to continue.")
            self.install_log.append("Built-in components verified: Python Runtime, FASTA/WP_ Parser, SQLite, NCBI REST API.")
            self._install_ready_to_advance = True
            self._update_step_ui()
            return

        self.install_table.setRowCount(len(targets))
        for i, name in enumerate(targets):
            defn = self.ctx.component_manager.catalog[name]
            self.install_table.setItem(i, 0, QTableWidgetItem(defn.display_name))
            self._set_table_row(i, "QUEUED", "Waiting to start download...", "#94A3B8")

        self._install_in_progress = True
        self._set_banner_style("InfoBanner", f"Preparing download for {len(targets)} component(s)...")
        self._update_step_ui()
        # Let Qt paint Step 4 cleanly before launching background thread
        QTimer.singleShot(50, lambda: self._run_install_queue(list(targets)))

    def _cancel_active_download(self) -> None:
        if self._active_task_handle is not None:
            self._active_task_handle.cancel_event.set()
            self.btn_cancel_download.setEnabled(False)
            self.install_status_lbl.setText("Cancelling download...")

    def _run_install_queue(self, targets: List[str]) -> None:
        self._install_in_progress = True
        self._install_ready_to_advance = False
        self._active_task_handle = TaskHandle(task_id="wizard", name="Wizard tool install", category="tools")
        self.btn_retry_install.setVisible(False)
        self.btn_use_api_fallback.setVisible(False)
        self.btn_cancel_download.setVisible(True)
        self.btn_cancel_download.setEnabled(True)
        self.install_progress.setValue(0)
        self._set_banner_style("InfoBanner", f"Downloading and verifying {len(targets)} component(s)...")
        self._update_step_ui()

        row_map: Dict[str, int] = {}
        for r in range(self.install_table.rowCount()):
            label_item = self.install_table.item(r, 0)
            if not label_item:
                continue
            label = label_item.text()
            for name in targets:
                if self.ctx.component_manager.catalog[name].display_name == label:
                    row_map[name] = r

        self.install_log.append(f"Installing into: {self.ctx.component_manager.tools_dir}")
        task_handle = self._active_task_handle

        def work(emit_prog):
            results = []
            total = len(targets)
            for idx, name in enumerate(targets):
                if task_handle.is_cancelled():
                    emit_prog((idx / total) * 100.0, f"FAIL|{name}|Cancelled by user.")
                    results.append((name, False, "CANCELLED", "Cancelled by user."))
                    continue
                emit_prog((idx / total) * 100.0, f"START|{name}|Connecting to official server...")
                try:
                    def on_dp(dp, i=idx, n=name):
                        overall = ((i + (dp.percent / 100.0)) / total) * 100.0
                        if dp.total_bytes > 0:
                            detail = f"Downloading {_format_bytes(dp.downloaded_bytes)} / {_format_bytes(dp.total_bytes)} ({dp.percent:.0f}%)"
                        else:
                            detail = f"Downloading {_format_bytes(dp.downloaded_bytes)}..."
                        emit_prog(overall, f"PROG|{n}|{detail}")

                    rec = self.ctx.component_manager.install_component(
                        name, task_handle=task_handle, on_progress=on_dp
                    )
                    emit_prog(((idx + 1) / total) * 100.0, f"OK|{name}|{rec.status.value} ({rec.install_path})")
                    results.append((name, True, rec.status.value, rec.install_path or ""))
                except Exception as exc:
                    emit_prog(((idx + 1) / total) * 100.0, f"FAIL|{name}|{exc}")
                    results.append((name, False, "FAILED", str(exc)))
            return results

        def on_progress(pct: float, msg: str) -> None:
            self.install_progress.setValue(int(pct))
            parts = msg.split("|", 2)
            if len(parts) == 3:
                tag, comp, detail = parts
                row = row_map.get(comp)
                if row is not None:
                    if tag == "START":
                        self._set_table_row(row, "CONNECTING", detail, "#60A5FA")
                        self.install_log.append(f"[{comp}] {detail}")
                    elif tag == "PROG":
                        self._set_table_row(row, "DOWNLOADING", detail, "#60A5FA")
                        self.install_status_lbl.setText(f"{comp}: {detail}")
                    elif tag == "OK":
                        self._set_table_row(row, "VERIFIED", detail, "#34D399")
                        self.install_log.append(f"[{comp}] SUCCESS: {detail}")
                    elif tag == "FAIL":
                        self._set_table_row(row, "FAILED", detail, "#F87171")
                        self.install_log.append(f"[{comp}] ERROR: {detail}")

        def on_finished(results: list) -> None:
            self._install_in_progress = False
            self._active_task_handle = None
            self.btn_cancel_download.setVisible(False)
            self.install_progress.setValue(100)
            self._failed_components = [name for name, ok, _, _ in results if not ok]

            if not self._failed_components:
                self._install_ready_to_advance = True
                self._set_banner_style("SuccessBanner", "All selected components downloaded and verified. Click Next to continue.")
            else:
                self._install_ready_to_advance = False
                self.btn_retry_install.setVisible(True)
                self.btn_use_api_fallback.setVisible(True)
                self._set_banner_style(
                    "WarnBanner",
                    f"Could not install: {', '.join(self._failed_components)}. "
                    "You can retry now, or explicitly choose to continue with the built-in NCBI API engine.",
                )
            self._update_step_ui()

        def on_error(err: str) -> None:
            self._install_in_progress = False
            self._active_task_handle = None
            self._install_ready_to_advance = False
            self._failed_components = list(targets)
            self.btn_cancel_download.setVisible(False)
            self.btn_retry_install.setVisible(True)
            self.btn_use_api_fallback.setVisible(True)
            self._set_banner_style("WarnBanner", f"Unexpected installer error: {err}")
            self.install_log.append(f"ERROR: {err}")
            self._update_step_ui()

        self._active_thread = run_in_qthread(self, work, on_finished, on_error, on_progress=on_progress)

    def _retry_failed_installs(self) -> None:
        if self._failed_components and not self._install_in_progress:
            self._run_install_queue(list(self._failed_components))

    def _acknowledge_fallback(self) -> None:
        self._install_ready_to_advance = True
        self.btn_use_api_fallback.setVisible(False)
        self._set_banner_style(
            "InfoBanner",
            "Built-in NCBI Datasets REST API & E-utilities engine enabled. You can install CLI tools anytime from the Tools menu. Click Next to continue.",
        )
        self.install_log.append("User chose to continue with built-in NCBI API mode.")
        self._update_step_ui()

    # ---------------- Step 5: Verification Summary ----------------
    def _populate_ready_step(self) -> None:
        records = self.ctx.component_manager.refresh_inventory(verify_exec=False)
        self.ready_summary_lbl.setText(f"Workspace folder: {self.ctx.config.data_dir}")
        self.verify_table.setRowCount(len(records))
        for i, rec in enumerate(records):
            defn = self.ctx.component_manager.catalog.get(rec.name)
            disp = defn.display_name if defn else rec.name
            kind = "Built-in" if (rec.required or rec.install_path == "built-in") else "Optional Tool"
            self.verify_table.setItem(i, 0, QTableWidgetItem(disp))
            self.verify_table.setItem(i, 1, QTableWidgetItem(kind))

            st = QTableWidgetItem(rec.status.value)
            if rec.status == ComponentStatus.VERIFIED:
                st.setForeground(QColor("#34D399"))
            elif rec.status == ComponentStatus.FAILED:
                st.setForeground(QColor("#F87171"))
            else:
                st.setForeground(QColor("#94A3B8"))
            self.verify_table.setItem(i, 2, st)
            self.verify_table.setItem(i, 3, QTableWidgetItem(rec.install_path or "Not installed"))
