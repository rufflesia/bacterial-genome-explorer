from __future__ import annotations

from pathlib import Path
from typing import Optional

from app.analysis.protein_dictionary import ProteinDictionary
from app.core.config import ConfigManager
from app.core.event_bus import EventBus
from app.core.task_manager import TaskManager
from app.domain.services.export_service import ExportService
from app.domain.services.organism_service import OrganismService
from app.domain.services.project_service import ProjectService
from app.domain.services.workflow_service import WorkflowService
from app.infrastructure.database.repository import DatabaseRepository
from app.infrastructure.logging.logger import configure_logging, get_logger, shutdown_logging
from app.infrastructure.ncbi.api_engine import NCBIAPIEngine
from app.infrastructure.ncbi.cli_engine import NCBIDatasetsCLIEngine
from app.infrastructure.ncbi.manager import NCBIManager
from app.infrastructure.tools.component_manager import ComponentManager


class ApplicationContext:
    def __init__(self, config_dir: Optional[Path] = None) -> None:
        self.config_manager = ConfigManager(config_dir=config_dir)
        self.config = self.config_manager.config
        self.config.ensure_directories()
        configure_logging(Path(self.config.logs_dir))
        self.logger = get_logger("application")

        self.event_bus = EventBus()
        self.task_manager = TaskManager(
            event_bus=self.event_bus, max_workers=max(2, self.config.max_concurrent_downloads)
        )
        self.repo = DatabaseRepository(Path(self.config.db_path))
        self.component_manager = ComponentManager(Path(self.config.tools_dir), self.repo)

        self.cli_engine = NCBIDatasetsCLIEngine(
            datasets_binary_getter=lambda: self.component_manager.get_executable_path("ncbi_datasets"),
            api_key_getter=self.config_manager.get_ncbi_api_key,
            timeout=max(120, self.config.timeout_seconds),
        )
        self.api_engine = NCBIAPIEngine(
            api_key_getter=self.config_manager.get_ncbi_api_key,
            email_getter=lambda: self.config.ncbi_email,
            timeout=self.config.timeout_seconds,
            max_retries=self.config.retry_count,
            cache_getter=self.repo.get_cached_query,
            cache_setter=self.repo.set_cached_query,
            cache_ttl_seconds=self.config.query_cache_ttl_minutes * 60,
        )
        self.ncbi_manager = NCBIManager(
            cli_engine=self.cli_engine, api_engine=self.api_engine,
            mode_getter=lambda: self.config.download_engine,
        )

        self.project_service = ProjectService(
            self.repo, Path(self.config.backup_dir), downloads_dir=Path(self.config.downloads_dir)
        )
        self.organism_service = OrganismService(self.repo, self.ncbi_manager)
        self.export_service = ExportService(self.repo, Path(self.config.data_dir))
        self.workflow_service = WorkflowService(
            repo=self.repo, ncbi=self.ncbi_manager,
            component_manager=self.component_manager,
            downloads_dir=Path(self.config.downloads_dir),
        )
        self.protein_dictionary = ProteinDictionary(self.repo.list_distinct_protein_terms())

        if self.config.last_project_id:
            try:
                self.project_service.open_project(self.config.last_project_id)
            except ValueError:
                pass

        if self.project_service.active_project_id is None:
            existing = self.project_service.list_projects()
            if existing:
                self.project_service.open_project(existing[0].id)
            else:
                self.project_service.create_project(
                    "Default Project",
                    "Automatically created workspace for genome and protein exploration.",
                )

    def refresh_protein_dictionary(self) -> None:
        terms = self.repo.list_distinct_protein_terms(self.project_service.active_project_id)
        self.protein_dictionary.update_project_terms(terms)

    def shutdown(self) -> None:
        self.logger.info("Shutting down Bacterial Genome Explorer gracefully.")
        self.config.last_project_id = self.project_service.active_project_id
        self.config_manager.save(self.config)
        self.task_manager.shutdown(wait=True)
        shutdown_logging()
