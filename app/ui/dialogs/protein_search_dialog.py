from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFileDialog,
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
)

from app.core.application import ApplicationContext
from app.domain.models.entities import Assembly, ProteinFamily
from app.ui.widgets.ghost_input import GhostTextEdit


@dataclass
class ProteinSearchRequest:
    families: List[ProteinFamily] = field(default_factory=list)
    enable_annotation: bool = True
    enable_blastp: bool = False
    enable_hmmer: bool = False
    auto_download_missing: bool = True


def parse_protein_queries(raw_text: str) -> List[Tuple[str, List[str]]]:
    results: List[Tuple[str, List[str]]] = []
    seen: set[str] = set()
    for line in raw_text.splitlines():
        line = line.strip()
        if not line:
            continue
        if ":" in line:
            name_part, syn_part = line.split(":", 1)
            name = name_part.strip()
            syns = [s.strip() for s in syn_part.split(",") if s.strip()]
            if name and name.lower() not in seen:
                seen.add(name.lower())
                results.append((name, syns))
        else:
            for token in line.split(","):
                name = token.strip()
                if name and name.lower() not in seen:
                    seen.add(name.lower())
                    results.append((name, []))
    return results


class ProteinSearchDialog(QDialog):
    def __init__(
        self,
        ctx: ApplicationContext,
        project_id: int,
        selected_assemblies: List[Assembly],
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.project_id = project_id
        self.selected_assemblies = selected_assemblies
        self.search_request: Optional[ProteinSearchRequest] = None

        self.setWindowTitle("Analyze Genomes — Search Proteins")
        self.setMinimumSize(580, 520)
        self.resize(620, 560)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(10)

        title = QLabel("Analyze Selected Genomes")
        title.setProperty("class", "PageTitle")
        lay.addWidget(title)

        names_preview = ", ".join(
            f"{a.organism_name or a.primary_accession} ({a.primary_accession})"
            for a in selected_assemblies[:3]
        )
        if len(selected_assemblies) > 3:
            names_preview += f" +{len(selected_assemblies) - 3} more"
        banner = QFrame()
        banner.setProperty("class", "InfoBanner")
        bl = QVBoxLayout(banner)
        lbl_sel = QLabel(f"Targets ({len(selected_assemblies)} genome(s)): {names_preview}")
        lbl_sel.setWordWrap(True)
        lbl_sel.setStyleSheet("font-weight: 600;")
        bl.addWidget(lbl_sel)
        lay.addWidget(banner)

        input_card = QFrame()
        input_card.setProperty("class", "Card")
        ic = QVBoxLayout(input_card)
        ic.setSpacing(6)
        ic.addWidget(QLabel("Protein / Gene Names (comma or newline separated; optional 'Name: syn1, syn2'):"))
        self.query_edit = GhostTextEdit()
        self.query_edit.setPlaceholderText("e.g., PspA, PspC, rpoB, gyrA (press Tab to accept suggestion)")
        self.query_edit.setMaximumHeight(82)
        self.query_edit.textChanged.connect(self._update_ghost_hint)
        ic.addWidget(self.query_edit)

        self.ghost_lbl = QLabel("")
        self.ghost_lbl.setProperty("class", "GhostHint")
        ic.addWidget(self.ghost_lbl)

        preset_row = QHBoxLayout()
        btn_pneumo = QPushButton("PspA, PspC, Ply, PsaA")
        btn_pneumo.setProperty("class", "SecondaryBtn")
        btn_pneumo.clicked.connect(self._fill_pneumo_preset)
        btn_core = QPushButton("rpoB, gyrA, recA, dnaK")
        btn_core.setProperty("class", "SecondaryBtn")
        btn_core.clicked.connect(self._fill_core_preset)
        preset_row.addWidget(QLabel("Presets:"))
        preset_row.addWidget(btn_pneumo)
        preset_row.addWidget(btn_core)
        preset_row.addStretch()
        ic.addLayout(preset_row)
        lay.addWidget(input_card)

        saved = self.ctx.repo.list_protein_families(project_id)
        self.saved_list = QListWidget()
        self.saved_list.setMaximumHeight(85)
        if saved:
            lay.addWidget(QLabel("Saved Protein Families in Project:"))
            for fam in saved:
                item = QListWidgetItem(
                    f"{fam.name}" + (f" ({', '.join(fam.synonyms)})" if fam.synonyms else "")
                )
                item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                item.setCheckState(Qt.Unchecked)
                item.setData(Qt.UserRole, fam)
                self.saved_list.addItem(item)
            lay.addWidget(self.saved_list)

        opt_card = QFrame()
        opt_card.setProperty("class", "Card")
        oc = QVBoxLayout(opt_card)
        oc.setSpacing(6)

        self.chk_annot = QCheckBox("Level A: Annotation & Synonym Search (Fast)")
        self.chk_annot.setChecked(True)
        oc.addWidget(self.chk_annot)

        blast_ok = bool(self.ctx.component_manager.get_executable_path("blast_plus"))
        self.chk_blast = QCheckBox(
            "Level B: Local BLASTp Homology Search"
            if blast_ok
            else "Level B: Local BLASTp (Install BLAST+ in Settings -> Manage CLI Tools)"
        )
        self.chk_blast.setEnabled(blast_ok)
        self.ref_fasta_edit = QLineEdit()
        self.ref_fasta_edit.setPlaceholderText("Reference protein FASTA (.faa)")
        self.ref_fasta_edit.setEnabled(blast_ok)
        btn_ref = QPushButton("Browse")
        btn_ref.setProperty("class", "SecondaryBtn")
        btn_ref.setEnabled(blast_ok)
        btn_ref.clicked.connect(self._browse_fasta)
        b_row = QHBoxLayout()
        b_row.addWidget(self.ref_fasta_edit, 1)
        b_row.addWidget(btn_ref)
        oc.addWidget(self.chk_blast)
        oc.addLayout(b_row)

        hmmer_ok = bool(self.ctx.component_manager.get_executable_path("hmmer"))
        self.chk_hmmer = QCheckBox(
            "Level C: Local HMMER Domain Search"
            if hmmer_ok
            else "Level C: Local HMMER (Install HMMER in Settings -> Manage CLI Tools)"
        )
        self.chk_hmmer.setEnabled(hmmer_ok)
        self.hmm_edit = QLineEdit()
        self.hmm_edit.setPlaceholderText(".hmm profile file")
        self.hmm_edit.setEnabled(hmmer_ok)
        btn_hmm = QPushButton("Browse")
        btn_hmm.setProperty("class", "SecondaryBtn")
        btn_hmm.setEnabled(hmmer_ok)
        btn_hmm.clicked.connect(self._browse_hmm)
        h_row = QHBoxLayout()
        h_row.addWidget(self.hmm_edit, 1)
        h_row.addWidget(btn_hmm)
        oc.addWidget(self.chk_hmmer)
        oc.addLayout(h_row)

        self.chk_auto_dl = QCheckBox("Auto-download missing protein FASTA from NCBI before analysis")
        self.chk_auto_dl.setChecked(True)
        oc.addWidget(self.chk_auto_dl)
        lay.addWidget(opt_card)

        btns = QHBoxLayout()
        btn_cancel = QPushButton("Cancel")
        btn_cancel.setProperty("class", "SecondaryBtn")
        btn_cancel.clicked.connect(self.reject)
        btn_run = QPushButton(f"Analyze {len(selected_assemblies)} Genome(s)")
        btn_run.setProperty("class", "SuccessBtn")
        btn_run.clicked.connect(self._submit)
        btns.addStretch()
        btns.addWidget(btn_cancel)
        btns.addWidget(btn_run)
        lay.addLayout(btns)

    def _update_ghost_hint(self) -> None:
        cur_pos = self.query_edit.textCursor().position()
        sug = self.ctx.protein_dictionary.suggest(self.query_edit.toPlainText()[:cur_pos])
        self.query_edit.set_suggestion(sug)
        self.ghost_lbl.setText(sug.ghost_hint)
        self.ghost_lbl.setProperty("class", "GhostHintActive" if sug.can_tab_accept else "GhostHint")
        self.ghost_lbl.style().unpolish(self.ghost_lbl)
        self.ghost_lbl.style().polish(self.ghost_lbl)

    def _fill_pneumo_preset(self) -> None:
        self.query_edit.setPlainText(
            "PspA: pneumococcal surface protein A, pspA\n"
            "PspC: CbpA, SpsA, choline binding protein A\n"
            "Ply: pneumolysin, ply\n"
            "PsaA: psaA, manganese ABC transporter substrate-binding lipoprotein"
        )

    def _fill_core_preset(self) -> None:
        self.query_edit.setPlainText("rpoB, gyrA, recA, dnaK")

    def _browse_fasta(self) -> None:
        p, _ = QFileDialog.getOpenFileName(self, "Select Reference FASTA", "", "FASTA (*.faa *.fa *.fasta)")
        if p:
            self.ref_fasta_edit.setText(p)

    def _browse_hmm(self) -> None:
        p, _ = QFileDialog.getOpenFileName(self, "Select HMM Profile", "", "HMM (*.hmm)")
        if p:
            self.hmm_edit.setText(p)

    def _submit(self) -> None:
        ref_fasta = self.ref_fasta_edit.text().strip() or None
        hmm_path = self.hmm_edit.text().strip() or None
        parsed = parse_protein_queries(self.query_edit.toPlainText())

        families: List[ProteinFamily] = []
        seen_names: set[str] = set()
        for name, syns in parsed:
            auto_syns = list(syns)
            for s in self.ctx.protein_dictionary.get_synonyms(name):
                if s not in auto_syns:
                    auto_syns.append(s)
            fam = ProteinFamily(
                project_id=self.project_id,
                name=name,
                synonyms=auto_syns,
                reference_fasta=ref_fasta,
                hmm_profile_path=hmm_path,
                evalue_threshold=self.ctx.config.blast_evalue,
                identity_threshold=self.ctx.config.blast_min_identity,
                coverage_threshold=self.ctx.config.blast_min_coverage,
            )
            saved = self.ctx.repo.upsert_protein_family(fam)
            families.append(saved)
            seen_names.add(saved.name.lower())

        for i in range(self.saved_list.count()):
            item = self.saved_list.item(i)
            if item.checkState() == Qt.Checked:
                fam = item.data(Qt.UserRole)
                if fam.name.lower() not in seen_names:
                    families.append(fam)
                    seen_names.add(fam.name.lower())

        if not families:
            QMessageBox.warning(self, "Protein Required", "Enter at least one protein name or check a saved family.")
            return

        if self.chk_blast.isChecked() and not any(f.reference_fasta for f in families):
            QMessageBox.warning(self, "Reference FASTA Required", "Select a reference FASTA file for BLASTp.")
            return
        if self.chk_hmmer.isChecked() and not any(f.hmm_profile_path for f in families):
            QMessageBox.warning(self, "HMM Profile Required", "Select a .hmm profile for HMMER.")
            return

        self.search_request = ProteinSearchRequest(
            families=families,
            enable_annotation=self.chk_annot.isChecked(),
            enable_blastp=self.chk_blast.isChecked(),
            enable_hmmer=self.chk_hmmer.isChecked(),
            auto_download_missing=self.chk_auto_dl.isChecked(),
        )
        self.accept()
