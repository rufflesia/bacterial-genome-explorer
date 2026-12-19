from __future__ import annotations

from PySide6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)
from app.core.application import ApplicationContext


class KpiCard(QFrame):
    def __init__(self, title: str, accent: str = "#F8FAFC") -> None:
        super().__init__()
        self.setProperty("class", "KpiCard")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 4, 6, 4)
        layout.setSpacing(2)
        t = QLabel(title)
        t.setProperty("class", "MutedText")
        self.value_lbl = QLabel("0")
        self.value_lbl.setStyleSheet(f"font-size: 20px; font-weight: 700; color: {accent};")
        layout.addWidget(t)
        layout.addWidget(self.value_lbl)

    def set_value(self, val: int) -> None:
        self.value_lbl.setText(f"{val:,}")


class DashboardPage(QWidget):
    def __init__(self, ctx: ApplicationContext, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 12)
        layout.setSpacing(10)

        top = QHBoxLayout()
        t_col = QVBoxLayout()
        t_col.setSpacing(1)
        title = QLabel("Dashboard")
        title.setProperty("class", "PageTitle")
        sub = QLabel("Overview of projects, indexed genomes, WP_ accessions, and background jobs.")
        sub.setProperty("class", "PageSubtitle")
        t_col.addWidget(title)
        t_col.addWidget(sub)
        top.addLayout(t_col, 1)

        self.project_badge = QLabel("Active Project: None")
        self.project_badge.setProperty("class", "BadgePill")
        btn = QPushButton("Refresh")
        btn.setProperty("class", "SecondaryBtn")
        btn.clicked.connect(self.refresh)
        top.addWidget(self.project_badge)
        top.addWidget(btn)
        layout.addLayout(top)

        grid = QGridLayout()
        grid.setSpacing(8)
        self.cards = {
            "total_projects": KpiCard("Total Projects", "#93C5FD"),
            "total_organisms": KpiCard("Organisms", "#E2E8F0"),
            "total_assemblies": KpiCard("Assemblies", "#E2E8F0"),
            "downloaded_genomes": KpiCard("Downloaded Genomes", "#34D399"),
            "total_proteins": KpiCard("Indexed Proteins", "#E2E8F0"),
            "total_wp_accessions": KpiCard("Unique WP_ IDs", "#60A5FA"),
            "successful_analyses": KpiCard("Completed Analyses", "#34D399"),
            "failed_analyses": KpiCard("Failed Analyses", "#F87171"),
            "active_jobs": KpiCard("Active Jobs", "#FBBF24"),
        }
        for i, card in enumerate(self.cards.values()):
            grid.addWidget(card, i // 3, i % 3)
        layout.addLayout(grid)

        jobs_lbl = QLabel("Recent Background Jobs")
        jobs_lbl.setStyleSheet("font-size: 13px; font-weight: 700; margin-top: 4px;")
        layout.addWidget(jobs_lbl)

        self.jobs_table = QTableWidget(0, 5)
        self.jobs_table.setHorizontalHeaderLabels(["Job ID", "Name", "Category", "State", "Progress"])
        self.jobs_table.verticalHeader().setVisible(False)
        self.jobs_table.verticalHeader().setDefaultSectionSize(26)
        self.jobs_table.setAlternatingRowColors(True)
        self.jobs_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.jobs_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.jobs_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        layout.addWidget(self.jobs_table, 1)
        self.refresh()

    def refresh(self) -> None:
        proj = self.ctx.project_service.get_active_project()
        pid = proj.id if proj else None
        self.project_badge.setText(f"Project: {proj.name}" if proj else "All Projects")
        for k, v in self.ctx.repo.get_dashboard_metrics(pid).items():
            if k in self.cards:
                self.cards[k].set_value(v)
        self.cards["active_jobs"].set_value(self.ctx.task_manager.active_count())
        tasks = self.ctx.task_manager.list_tasks()
        self.jobs_table.setRowCount(len(tasks))
        for i, t in enumerate(tasks):
            for j, v in enumerate([t.task_id, t.name, t.category, t.state.value, f"{t.progress:.1f}% {t.message}"]):
                self.jobs_table.setItem(i, j, QTableWidgetItem(v))
