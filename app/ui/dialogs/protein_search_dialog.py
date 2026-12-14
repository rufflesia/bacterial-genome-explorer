from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDoubleSpinBox,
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


@dataclass
class ProteinSearchRequest:
    families: List[ProteinFamily] = field(default_factory=list)
    enable_annotation: bool = True
    enable_blastp: bool = False
    enable_hmmer: bool = False
    auto_download_missing: bool = True


def parse_protein_queries(raw_text: str) -> List[Tuple[str, List[str]]]:
    """Parses user-entered protein names.
    Supports comma/newline separated names, plus optional 'Name: syn1, syn2' lines."""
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
    """Focused dialog allowing the user to type protein names or pick saved families
    and immediately search them across the selected bacteria."""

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

        self.setWindowTitle("Search Proteins in Selected Bacteria")
        self.setMinimumSize(620, 560)
        self.resize(660, 600)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 20, 22, 18)
        lay.setSpacing(12)

        title = QLabel("Search Proteins")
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
        lbl_sel = QLabel(f"Target Bacteria ({len(selected_assemblies)} selected): {names_preview}")
        lbl_sel.setWordWrap(True)
        lbl_sel.setStyleSheet("font-weight: 600;")
        bl.addWidget(lbl_sel)
        lay.addWidget(banner)

        # Protein names input card
        input_card = QFrame()
        input_card.setProperty("class", "Card")
        ic = QVBoxLayout(input_card)
        ic.setSpacing(8)
        ic.addWidget(QLabel("Enter Protein / Gene Names to Search (comma or newline separated):"))
        self.query_edit = QTextEdit()
        self.query_edit.setPlaceholderText(
            "Examples:\n"
            "rpoB, gyrA, dnaK\n"
            "PspA: pneumococcal surface protein A, pspA\n"
            "PspC: CbpA, SpsA, choline binding protein A"
        )
        self.query_edit.setMaximumHeight(95)
        ic.addWidget(self.query_edit)

        preset_row = QHBoxLayout()
        preset_lbl = QLabel("Quick presets:")
        preset_lbl.setProperty("class", "MutedText")
        btn_pneumo = QPushButton("PspA, PspC, Ply, PsaA")
        btn_pneumo.setProperty("class", "SecondaryBtn")
        btn_pneumo.clicked.connect(self._fill_pneumo_preset)
        btn_core = QPushButton("rpoB, gyrA, recA, dnaK")
        btn_core.setProperty("class", "SecondaryBtn")
        btn_core.clicked.connect(self._fill_core_preset)
        preset_row.addWidget(preset_lbl)
        preset_row.addWidget(btn_pneumo)
        preset_row.addWidget(btn_core)
        preset_row.addStretch()
        ic.addLayout(preset_row)
        lay.addWidget(input_card)

        # Previously saved families in project
        saved = self.ctx.repo.list_protein_families(project_id)
        self.saved_list = QListWidget()
        self.saved_list.setMaximumHeight(100)
        if saved:
            lay.addWidget(QLabel("Or include saved protein families from this project:"))
            for fam in saved:
                item = QListWidgetItem(
                    f"{fam.name}" + (f" ({', '.join(fam.synonyms)})" if fam.synonyms else "")
                )
                item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                item.setCheckState(Qt.Unchecked)
                item.setData(Qt.UserRole, fam)
                self.saved_list.addItem(item)
            lay.addWidget(self.saved_list)

        # Search Methods & Auto-download
        opt_card = QFrame()
        opt_card.setProperty("class", "Card")
        oc = QVBoxLayout(opt_card)
        oc.setSpacing(8)

        self.chk_annot = QCheckBox("Annotation Search (Protein names, descriptions & gene symbols — Fast)")
        self.chk_annot.setChecked(True)
        oc.addWidget(self.chk_annot)

        blast_ok = bool(self.ctx.component_manager.get_executable_path("blast_plus"))
        self.chk_blast = QCheckBox(
            "Local BLASTp Homology Search"
            if blast_ok
            else "Local BLASTp Homology Search (Install BLAST+ in Tools to enable)"
        )
        self.chk_blast.setEnabled(blast_ok)
        self.ref_fasta_edit = QLineEdit()
        self.ref_fasta_edit.setPlaceholderText("Optional reference protein FASTA (.faa) for BLASTp")
        self.ref_fasta_edit.setEnabled(blast_ok)
        btn_ref = QPushButton("Browse...")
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
            "Local HMMER Domain Search"
            if hmmer_ok
            else "Local HMMER Domain Search (Install HMMER in Tools to enable)"
        )
        self.chk_hmmer.setEnabled(hmmer_ok)
        self.hmm_edit = QLineEdit()
        self.hmm_edit.setPlaceholderText("Optional .hmm profile for HMMER")
        self.hmm_edit.setEnabled(hmmer_ok)
        btn_hmm = QPushButton("Browse...")
        btn_hmm.setProperty("class", "SecondaryBtn")
        btn_hmm.setEnabled(hmmer_ok)
        btn_hmm.clicked.connect(self._browse_hmm)
        h_row = QHBoxLayout()
        h_row.addWidget(self.hmm_edit, 1)
        h_row.addWidget(btn_hmm)
        oc.addWidget(self.chk_hmmer)
        oc.addLayout(h_row)

        self.chk_auto_dl = QCheckBox("Automatically download missing protein FASTA from NCBI before searching")
        self.chk_auto_dl.setChecked(True)
        oc.addWidget(self.chk_auto_dl)
        lay.addWidget(opt_card)

        # Footer buttons
        btns = QHBoxLayout()
        btn_cancel = QPushButton("Cancel")
        btn_cancel.setProperty("class", "SecondaryBtn")
        btn_cancel.clicked.connect(self.reject)
        btn_run = QPushButton(f"Search in {len(selected_assemblies)} Selected Bacteria")
        btn_run.setProperty("class", "SuccessBtn")
        btn_run.clicked.connect(self._submit)
        btns.addStretch()
        btns.addWidget(btn_cancel)
        btns.addWidget(btn_run)
        lay.addLayout(btns)

    def _fill_pneumo_preset(self) -> None:
        self.query_edit.setPlainText(
            "PspA: pneumococcal surface protein A, pspA\n"
            "PspC: CbpA, SpsA, choline binding protein A\n"
            "Ply: pneumolysin, ply\n"
            "PsaA: psaA, manganese ABC transporter substrate-binding lipoprotein"
        )

    def _fill_core_preset(self) -> None:
        self.query_edit.setPlainText(
            "rpoB: DNA-directed RNA polymerase subunit beta\n"
            "gyrA: DNA gyrase subunit A\n"
            "recA: recombinase RecA\n"
            "dnaK: molecular chaperone DnaK"
        )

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
            fam = ProteinFamily(
                project_id=self.project_id,
                name=name,
                synonyms=syns,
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
            QMessageBox.warning(
                self,
                "Protein Name Required",
                "Please enter at least one protein name (or check a saved family) to search.",
            )
            return

        if self.chk_blast.isChecked() and not any(f.reference_fasta for f in families):
            QMessageBox.warning(
                self,
                "Reference FASTA Required",
                "BLASTp requires a reference protein FASTA (.faa) file. Browse for one or uncheck BLASTp.",
            )
            return

        if self.chk_hmmer.isChecked() and not any(f.hmm_profile_path for f in families):
            QMessageBox.warning(
                self,
                "HMM Profile Required",
                "HMMER requires a .hmm profile file. Browse for one or uncheck HMMER.",
            )
            return

        self.search_request = ProteinSearchRequest(
            families=families,
            enable_annotation=self.chk_annot.isChecked(),
            enable_blastp=self.chk_blast.isChecked(),
            enable_hmmer=self.chk_hmmer.isChecked(),
            auto_download_missing=self.chk_auto_dl.isChecked(),
        )
        self.accept()
