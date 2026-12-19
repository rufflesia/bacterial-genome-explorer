from __future__ import annotations

import json
import shutil
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

from app.core.config import default_creator_name
from app.domain.models.entities import Project
from app.infrastructure.database.repository import DatabaseRepository
from app.reporting.csv_exporter import export_project_to_csv_bundle
from app.reporting.excel_exporter import export_project_to_excel


class ProjectService:
    def __init__(self, repo: DatabaseRepository, backup_dir: Path, downloads_dir: Optional[Path] = None) -> None:
        self.repo = repo
        self.backup_dir = Path(backup_dir)
        self.downloads_dir = Path(downloads_dir) if downloads_dir else None
        self.active_project_id: Optional[int] = None

    def create_project(
        self,
        name: str,
        description: str = "",
        creator: str = "",
        search_params: Optional[dict] = None,
    ) -> Project:
        proj = Project(
            name=name.strip(),
            description=description.strip(),
            creator=creator.strip() or default_creator_name(),
            search_params=search_params or {},
        )
        created = self.repo.create_project(proj)
        self.active_project_id = created.id
        self.repo.add_app_log("INFO", "project", f"Created project '{created.name}' (by {created.creator})", project_id=created.id)
        return created

    def open_project(self, project_id: int) -> Project:
        proj = self.repo.get_project(project_id)
        if not proj:
            raise ValueError(f"Project ID {project_id} not found.")
        self.active_project_id = proj.id
        return proj

    def close_project(self) -> None:
        self.active_project_id = None

    def list_projects(self, include_archived: bool = False) -> List[Project]:
        return self.repo.list_projects(include_archived=include_archived)

    def get_active_project(self) -> Optional[Project]:
        if self.active_project_id is None:
            return None
        return self.repo.get_project(self.active_project_id)

    def get_project_disk_bytes(self, project_id: int) -> int:
        total = 0
        if self.downloads_dir:
            pdir = self.downloads_dir / f"project_{project_id}"
            if pdir.exists():
                for f in pdir.rglob("*"):
                    if f.is_file():
                        try:
                            total += f.stat().st_size
                        except OSError:
                            pass
        return total

    def backup_database(self, label: str = "manual") -> Path:
        return self.repo.backup(self.backup_dir, label=label)

    def export_project_archive(self, project_id: int, target_zip: Path) -> Path:
        proj = self.repo.get_project(project_id)
        if not proj:
            raise ValueError(f"Project {project_id} not found.")
        target_zip = Path(target_zip)
        target_zip.parent.mkdir(parents=True, exist_ok=True)
        tmp_dir = target_zip.parent / f".export_proj_{project_id}"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        try:
            excel_path = export_project_to_excel(
                self.repo, project_id, tmp_dir / "Bacterial_Genome_Analysis.xlsx"
            )
            csv_files = export_project_to_csv_bundle(self.repo, project_id, tmp_dir / "csv")
            meta_path = tmp_dir / "project_metadata.json"
            meta_path.write_text(
                json.dumps(
                    {"project": proj.model_dump(mode="json"), "exported_at": datetime.now(timezone.utc).isoformat()},
                    indent=2, ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            with zipfile.ZipFile(target_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.write(meta_path, arcname="project_metadata.json")
                zf.write(excel_path, arcname="Bacterial_Genome_Analysis.xlsx")
                for _, p in csv_files.items():
                    zf.write(p, arcname=f"csv/{p.name}")
            return target_zip
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)
