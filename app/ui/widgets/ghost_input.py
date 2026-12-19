from __future__ import annotations

from typing import Optional
from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QLineEdit, QTextEdit

from app.analysis.protein_dictionary import ProteinSuggestion, apply_token_completion


class GhostLineEdit(QLineEdit):
    """QLineEdit supporting non-destructive ghost suggestions with Tab-key acceptance.
    Never modifies text on its own; pressing Tab replaces ONLY the active word when a suggestion exists."""

    suggestion_accepted = Signal(str)

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._current_suggestion: Optional[ProteinSuggestion] = None

    def set_suggestion(self, suggestion: Optional[ProteinSuggestion]) -> None:
        self._current_suggestion = suggestion

    def event(self, ev: QEvent) -> bool:
        if ev.type() == QEvent.KeyPress:
            kev: QKeyEvent = ev  # type: ignore[assignment]
            if kev.key() == Qt.Key_Tab and kev.modifiers() == Qt.NoModifier:
                if self._accept_suggestion():
                    return True
        return super().event(ev)

    def _accept_suggestion(self) -> bool:
        sug = self._current_suggestion
        if not sug or not sug.can_tab_accept or not sug.suggested_name:
            return False
        pos = self.cursorPosition()
        text = self.text()
        left = text[:pos]
        right = text[pos:]
        new_left = apply_token_completion(left, sug.suggested_name)
        if new_left == left:
            return False
        self.setText(new_left + right)
        self.setCursorPosition(len(new_left))
        self.suggestion_accepted.emit(sug.suggested_name)
        return True


class GhostTextEdit(QTextEdit):
    """QTextEdit supporting Tab-key acceptance for the active token in Multi-Search or Analyze dialogs."""

    suggestion_accepted = Signal(str)

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._current_suggestion: Optional[ProteinSuggestion] = None

    def set_suggestion(self, suggestion: Optional[ProteinSuggestion]) -> None:
        self._current_suggestion = suggestion

    def event(self, ev: QEvent) -> bool:
        if ev.type() == QEvent.KeyPress:
            kev: QKeyEvent = ev  # type: ignore[assignment]
            if kev.key() == Qt.Key_Tab and kev.modifiers() == Qt.NoModifier:
                if self._accept_suggestion():
                    return True
        return super().event(ev)

    def _accept_suggestion(self) -> bool:
        sug = self._current_suggestion
        if not sug or not sug.can_tab_accept or not sug.suggested_name:
            return False
        cursor = self.textCursor()
        pos = cursor.position()
        full = self.toPlainText()
        left = full[:pos]
        right = full[pos:]
        new_left = apply_token_completion(left, sug.suggested_name)
        if new_left == left:
            return False
        self.setPlainText(new_left + right)
        new_cur = self.textCursor()
        new_cur.setPosition(len(new_left))
        self.setTextCursor(new_cur)
        self.suggestion_accepted.emit(sug.suggested_name)
        return True
