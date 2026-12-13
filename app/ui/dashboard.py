from __future__ import annotations

from PySide6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)
from app.core.application import ApplicationContext


class KpiCard(QFrame):
    def __init__(self, title: str) -> None:
        super().__init__()
        self.setProperty("class", "KpiCard")
        layout = QVBoxLayout(self)
        t = QLabel(title)
        t.setStyleSheet("color: #94A3B8; font-size: 12px;")
        self.value_lbl = QLabel("0")
        self.value_lbl.setStyleSheet("font-size: 24px; font-weight: 700;")
        layout.addWidget(t)
        layout.addWidget(self.value_lbl)

    def set_value(self, val: int) -> None:
        self.value_lbl.setText(f"{val:,}")


class DashboardPage(QWidget):
    def __init__(self, ctx: ApplicationContext, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        title = QLabel("Dashboard")
        title.setStyleSheet("font-size: 22px; font-weight: 700;")
        self.project_badge = QLabel("Active Project: None")
        btn = QPushButton("Refresh")
        btn.clicked.connect(self.refresh)
        top.addWidget(title)
        top.addStretch()
        top.addWidget(self.project_badge)
        top.addWidget(btn)
        layout.addLayout(top)

        grid = QGridLayout()
        self.cards = {
            "total_projects": KpiCard("Total Projects"),
            "total_organisms": KpiCard("Total Organisms"),
            "total_assemblies": KpiCard("Total Assemblies"),
            "downloaded_genomes": KpiCard("Downloaded Genomes"),
            "total_proteins": KpiCard("Total Proteins"),
            "total_wp_accessions": KpiCard("Total WP_ Accessions"),
            "successful_analyses": KpiCard("Successful Analyses"),
            "failed_analyses": KpiCard("Failed Analyses"),
            "active_jobs": KpiCard("Active Jobs"),
        }
        for i, card in enumerate(self.cards.values()):
            grid.addWidget(card, i // 3, i % 3)
        layout.addLayout(grid)

        self.jobs_table = QTableWidget(0, 5)
        self.jobs_table.setHorizontalHeaderLabels(["Job ID", "Name", "Category", "State", "Progress"])
        self.jobs_table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.jobs_table)
        self.refresh()

    def refresh(self) -> None:
        proj = self.ctx.project_service.get_active_project()
        pid = proj.id if proj else None
        self.project_badge.setText(f"Active Project: {proj.name}" if proj else "Active Project: All")
        for k, v in self.ctx.repo.get_dashboard_metrics(pid).items():
            if k in self.cards:
                self.cards[k].set_value(v)
        self.cards["active_jobs"].set_value(self.ctx.task_manager.active_count())
        tasks = self.ctx.task_manager.list_tasks()
        self.jobs_table.setRowCount(len(tasks))
        for i, t in enumerate(tasks):
            for j, v in enumerate([t.task_id, t.name, t.category, t.state.value, f"{t.progress:.1f}% {t.message}"]):
                self.jobs_table.setItem(i, j, QTableWidgetItem(v))
