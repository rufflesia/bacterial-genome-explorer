from __future__ import annotations

from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from app.core.application import ApplicationContext
from app.core.config import APP_DISPLAY_NAME, APP_VERSION, default_creator_name


def _fmt_size(num_bytes: int) -> str:
    if num_bytes <= 0:
        return "0 KB"
    if num_bytes < 1024 * 1024:
        return f"{num_bytes / 1024:.1f} KB"
    return f"{num_bytes / (1024 * 1024):.1f} MB"


class ProjectLauncherDialog(QDialog):
    def __init__(self, ctx: ApplicationContext, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.selected_project_id: Optional[int] = None

        self.setWindowTitle(f"{APP_DISPLAY_NAME} — Projects")
        self.setMinimumSize(780, 480)
        self.resize(820, 510)

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 18)
        root.setSpacing(14)

        # Top Brand Header
        hdr = QHBoxLayout()
        hdr.setSpacing(10)
        icon_lbl = QLabel()
        icon_file = Path(__file__).parent.parent / "resources" / "icons" / "app_icon.png"
        if icon_file.exists():
            pm = QPixmap(str(icon_file)).scaled(36, 36, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            icon_lbl.setPixmap(pm)
            hdr.addWidget(icon_lbl)
        t_col = QVBoxLayout()
        t_col.setSpacing(1)
        title = QLabel(APP_DISPLAY_NAME)
        title.setProperty("class", "PageTitle")
        sub = QLabel(f"v{APP_VERSION}  —  Select an existing project or create a new workspace to begin.")
        sub.setProperty("class", "PageSubtitle")
        t_col.addWidget(title)
        t_col.addWidget(sub)
        hdr.addLayout(t_col, 1)
        root.addLayout(hdr)

        # Two clean side-by-side cards: Existing Projects (left) | New Project (right)
        body = QHBoxLayout()
        body.setSpacing(14)

        left_card = QFrame()
        left_card.setProperty("class", "Card")
        lc = QVBoxLayout(left_card)
        lc.setSpacing(8)
        lc_hdr = QLabel("Existing Projects")
        lc_hdr.setStyleSheet("font-size: 14px; font-weight: 700; color: #93C5FD;")
        lc.addWidget(lc_hdr)

        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Filter projects...")
        self.filter_edit.textChanged.connect(self._filter_list)
        lc.addWidget(self.filter_edit)

        self.proj_list = QListWidget()
        self.proj_list.setObjectName("NavList")
        self.proj_list.itemDoubleClicked.connect(lambda _it: self._open_selected())
        lc.addWidget(self.proj_list, 1)

        btn_row = QHBoxLayout()
        self.btn_open = QPushButton("Open Project")
        self.btn_open.setProperty("class", "SuccessBtn")
        self.btn_open.clicked.connect(self._open_selected)
        self.btn_delete = QPushButton("Delete")
        self.btn_delete.setProperty("class", "DangerBtn")
        self.btn_delete.clicked.connect(self._delete_selected)
        btn_row.addWidget(self.btn_open, 1)
        btn_row.addWidget(self.btn_delete)
        lc.addLayout(btn_row)
        body.addWidget(left_card, 3)

        right_card = QFrame()
        right_card.setProperty("class", "Card")
        rc = QVBoxLayout(right_card)
        rc.setSpacing(8)
        rc_hdr = QLabel("New Project")
        rc_hdr.setStyleSheet("font-size: 14px; font-weight: 700; color: #34D399;")
        rc.addWidget(rc_hdr)

        rc.addWidget(QLabel("Project Name *"))
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("e.g., S_pneumoniae_Virulence_2026")
        rc.addWidget(self.name_edit)

        rc.addWidget(QLabel("Created By"))
        self.creator_edit = QLineEdit(default_creator_name())
        rc.addWidget(self.creator_edit)

        rc.addWidget(QLabel("Description (optional)"))
        self.desc_edit = QTextEdit()
        self.desc_edit.setPlaceholderText("Study goal, strain cohort, or target protein families...")
        self.desc_edit.setMaximumHeight(110)
        rc.addWidget(self.desc_edit)

        rc.addStretch()
        self.btn_create = QPushButton("Create & Open Project")
        self.btn_create.clicked.connect(self._create_project)
        rc.addWidget(self.btn_create)
        body.addWidget(right_card, 2)

        root.addLayout(body, 1)
        self._load_projects()

    def _load_projects(self) -> None:
        self.proj_list.clear()
        projects = self.ctx.project_service.list_projects()
        active_id = self.ctx.project_service.active_project_id
        selected_row = 0
        for idx, p in enumerate(projects):
            assert p.id is not None
            metrics = self.ctx.repo.get_dashboard_metrics(p.id)
            sz = _fmt_size(self.ctx.project_service.get_project_disk_bytes(p.id))
            date_str = (p.created_at or "")[:10]
            creator = p.creator or "Researcher"
            text = (
                f"{p.name}   (v{p.export_version})\n"
                f"  {metrics['total_assemblies']} genomes · {metrics['total_proteins']:,} proteins · {sz} · {creator} · {date_str}"
            )
            item = QListWidgetItem(text)
            item.setData(Qt.UserRole, p.id)
            self.proj_list.addItem(item)
            if p.id == active_id:
                selected_row = idx
        if self.proj_list.count() > 0:
            self.proj_list.setCurrentRow(selected_row)
        self.btn_open.setEnabled(self.proj_list.count() > 0)
        self.btn_delete.setEnabled(self.proj_list.count() > 0)

    def _filter_list(self) -> None:
        q = self.filter_edit.text().strip().lower()
        for i in range(self.proj_list.count()):
            it = self.proj_list.item(i)
            it.setHidden(bool(q) and q not in it.text().lower())

    def _open_selected(self) -> None:
        it = self.proj_list.currentItem()
        if it is None:
            return
        pid = int(it.data(Qt.UserRole))
        self.ctx.project_service.open_project(pid)
        self.ctx.refresh_protein_dictionary()
        self.selected_project_id = pid
        self.accept()

    def _delete_selected(self) -> None:
        it = self.proj_list.currentItem()
        if it is None:
            return
        pid = int(it.data(Qt.UserRole))
        proj = self.ctx.repo.get_project(pid)
        if not proj:
            return
        reply = QMessageBox.question(
            self, "Delete Project", f"Delete project '{proj.name}' and all its indexed database records?"
        )
        if reply == QMessageBox.Yes:
            self.ctx.repo.delete_project(pid)
            if self.ctx.project_service.active_project_id == pid:
                self.ctx.project_service.close_project()
            self._load_projects()

    def _create_project(self) -> None:
        name = self.name_edit.text().strip()
        if not name:
            QMessageBox.warning(self, "Name Required", "Please enter a project name.")
            return
        try:
            proj = self.ctx.project_service.create_project(
                name=name,
                description=self.desc_edit.toPlainText().strip(),
                creator=self.creator_edit.text().strip(),
            )
            self.ctx.refresh_protein_dictionary()
            self.selected_project_id = proj.id
            self.accept()
        except Exception as exc:
            QMessageBox.critical(self, "Could Not Create Project", str(exc))
