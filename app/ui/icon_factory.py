from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap


def make_nav_icon(kind: str, color_hex: str = "#94A3B8", size: int = 18) -> QIcon:
    """Draws minimal anti-aliased vector icons so navigation looks identical on Windows/macOS/Linux."""
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)

    pen = QPen(QColor(color_hex), 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)

    m = 2.5
    w = size - 2 * m
    cx = size / 2.0
    cy = size / 2.0

    if kind == "explorer":
        p.drawEllipse(QRectF(m, m, w, w))
        p.drawLine(QPointF(cx - 3.5, cy + 3.5), QPointF(cx + 3.5, cy - 3.5))
        p.drawLine(QPointF(cx + 3.5, cy - 3.5), QPointF(cx + 0.6, cy - 3.5))
        p.drawLine(QPointF(cx + 3.5, cy - 3.5), QPointF(cx + 3.5, cy - 0.6))
    elif kind == "dashboard":
        gap = 2.0
        cell = (w - gap) / 2.0
        p.drawRoundedRect(QRectF(m, m, cell, cell), 1.5, 1.5)
        p.drawRoundedRect(QRectF(m + cell + gap, m, cell, cell), 1.5, 1.5)
        p.drawRoundedRect(QRectF(m, m + cell + gap, cell, cell), 1.5, 1.5)
        p.drawRoundedRect(QRectF(m + cell + gap, m + cell + gap, cell, cell), 1.5, 1.5)
    elif kind == "projects":
        p.drawRoundedRect(QRectF(m, m + 2.5, w, w - 3.0), 2.0, 2.0)
        p.drawLine(QPointF(m + 1.0, m + 2.5), QPointF(m + 5.5, m + 2.5))
        p.drawLine(QPointF(m + 5.5, m + 2.5), QPointF(m + 7.2, m + 4.5))
    elif kind == "results":
        p.drawRoundedRect(QRectF(m, m, w, w), 2.0, 2.0)
        p.drawLine(QPointF(m + 3.0, cy + 3.2), QPointF(m + 3.0, cy + 0.5))
        p.drawLine(QPointF(cx, cy + 3.2), QPointF(cx, cy - 2.5))
        p.drawLine(QPointF(size - m - 3.0, cy + 3.2), QPointF(size - m - 3.0, cy - 0.8))
    elif kind == "downloads":
        p.drawLine(QPointF(cx, m + 1.0), QPointF(cx, size - m - 4.0))
        p.drawLine(QPointF(cx - 3.2, size - m - 7.0), QPointF(cx, size - m - 3.8))
        p.drawLine(QPointF(cx + 3.2, size - m - 7.0), QPointF(cx, size - m - 3.8))
        p.drawLine(QPointF(m + 1.0, size - m - 1.0), QPointF(size - m - 1.0, size - m - 1.0))
    elif kind == "tools":
        p.drawEllipse(QRectF(cx - 3.2, cy - 3.2, 6.4, 6.4))
        for dx, dy in [(0, -5.5), (0, 5.5), (-5.5, 0), (5.5, 0)]:
            p.drawLine(QPointF(cx + dx * 0.65, cy + dy * 0.65), QPointF(cx + dx, cy + dy))
    elif kind == "settings":
        p.drawLine(QPointF(m + 1.0, m + 3.0), QPointF(size - m - 1.0, m + 3.0))
        p.drawLine(QPointF(m + 1.0, cy), QPointF(size - m - 1.0, cy))
        p.drawLine(QPointF(m + 1.0, size - m - 3.0), QPointF(size - m - 1.0, size - m - 3.0))
        p.setBrush(QColor(color_hex))
        p.drawEllipse(QRectF(m + 3.0, m + 1.4, 3.2, 3.2))
        p.drawEllipse(QRectF(size - m - 6.2, cy - 1.6, 3.2, 3.2))
        p.drawEllipse(QRectF(cx - 1.6, size - m - 4.6, 3.2, 3.2))
    else:
        p.drawEllipse(QRectF(m, m, w, w))
        p.drawLine(QPointF(cx, cy - 0.5), QPointF(cx, cy + 3.5))
        p.drawPoint(QPointF(cx, cy - 3.3))

    p.end()
    return QIcon(pm)
