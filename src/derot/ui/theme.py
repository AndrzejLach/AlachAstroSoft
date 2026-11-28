"""Alach design-system tokens for Qt (https://claude.ai/artifact/VVWoHEGVjPYjqyWTdTALEG).

Dark is the brand's home; the light theme follows the system setting.
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication


@dataclass(frozen=True)
class Tokens:
    bg: str
    panel: str
    ink: str
    muted: str
    line: str
    chip: str
    chip_on: str
    chip_on_fg: str
    sel: str
    astro: str
    on_astro: str
    run: str
    plate: str = "#000000"
    sky_ink: str = "#c9d1e6"


DARK = Tokens(
    "#121518",
    "#171b1f",
    "#e7eaec",
    "#93a0a8",
    "#2a3036",
    "#232a30",
    "#e7eaec",
    "#121518",
    "#3ee0d0",
    "#33d1c1",
    "#062421",
    "#ffa62b",
)
LIGHT = Tokens(
    "#f2f2f2",
    "#fafafa",
    "#1d2226",
    "#5f6a72",
    "#d9dcde",
    "#e6e8ea",
    "#1d2226",
    "#f2f2f2",
    "#008c8c",
    "#0b7f74",
    "#ffffff",
    "#c77700",
)


def current_tokens() -> Tokens:
    hints = QGuiApplication.styleHints()
    return LIGHT if hints.colorScheme() == Qt.ColorScheme.Light else DARK


def load_bundled_fonts() -> None:
    """Register the Geist TTFs shipped with derot (SIL Open Font License, fonts/OFL.txt)."""
    from pathlib import Path

    for f in sorted((Path(__file__).parent / "fonts").glob("*.ttf")):
        QFontDatabase.addApplicationFont(str(f))


def font_family() -> str:
    return "Geist" if "Geist" in QFontDatabase.families() else ""


def stylesheet(t: Tokens) -> str:
    return f"""
    QWidget {{ background: {t.bg}; color: {t.ink}; font-size: 13px; }}
    QMainWindow::separator {{ background: {t.line}; width: 1px; height: 1px; }}
    QTabWidget::pane {{ border: 0; border-top: 1px solid {t.line}; }}
    QTabBar::tab {{ background: transparent; color: {t.muted}; padding: 6px 2px 4px 2px;
                    margin-right: 16px; border: 0; border-bottom: 1px solid transparent;
                    font-size: 14px; font-weight: 500; }}
    QTabBar::tab:selected {{ color: {t.ink}; border-bottom: 1px solid {t.astro}; }}
    QPushButton, QToolButton {{ background: {t.chip}; color: {t.ink}; border: 0;
                    border-radius: 4px; padding: 5px 9px; font-weight: 500; }}
    QPushButton:hover, QToolButton:hover {{ background: {t.panel}; }}
    QPushButton:checked, QToolButton:checked {{ background: {t.chip_on}; color: {t.chip_on_fg}; }}
    QPushButton:default {{ background: {t.astro}; color: {t.on_astro}; }}
    QPushButton:disabled {{ color: {t.muted}; }}
    QPushButton:focus, QToolButton:focus, QLineEdit:focus, QComboBox:focus,
    QDateTimeEdit:focus {{ outline: none; border: 2px solid {t.sel}; }}
    QLineEdit, QComboBox, QDateTimeEdit, QDoubleSpinBox {{ background: {t.panel};
                    border: 1px solid {t.line}; border-radius: 4px; padding: 4px 6px; }}
    QListWidget, QTableWidget {{ background: {t.bg}; border: 1px solid {t.line};
                    gridline-color: {t.line}; alternate-background-color: {t.panel};
                    outline: 0; }}
    QListWidget:focus, QTableWidget:focus {{ border: 1px solid {t.line}; }}
    QListWidget::item {{ padding: 4px 6px; }}
    QListWidget::item:selected, QTableWidget::item:selected {{ background: {t.chip};
                    color: {t.ink}; }}
    QListWidget::item:focus, QTableWidget::item:focus {{ outline: 0; border: 0; }}
    QHeaderView::section {{ background: {t.panel}; color: {t.muted}; border: 0;
                    border-bottom: 1px solid {t.line}; padding: 4px 6px; font-weight: 500; }}
    QCheckBox {{ background: transparent; }}
    QProgressBar {{ background: {t.chip}; color: {t.ink}; border: 0; border-radius: 6px;
                    height: 18px; text-align: center; font-weight: 500; }}
    QProgressBar::chunk {{ background: {t.astro}; border-radius: 6px; }}
    QLabel#muted {{ color: {t.muted}; }}
    QLabel#stat {{ font-size: 22px; font-weight: 600; }}
    QLabel#wordmark {{ font-size: 22px; font-weight: 700; }}
    QFrame#panel {{ background: {t.panel}; border-left: 1px solid {t.line}; }}
    QGraphicsView {{ background: {t.plate}; border: 0; }}
    QScrollBar:vertical, QScrollBar:horizontal {{ background: transparent; width: 10px;
                    height: 10px; }}
    QScrollBar::handle {{ background: rgba(147,160,168,.30); border-radius: 4px; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
    """


def apply(app: QApplication) -> Tokens:
    t = current_tokens()
    load_bundled_fonts()
    fam = font_family()
    if fam:
        app.setFont(QFont(fam, 13))
    pal = app.palette()
    for role, value in (
        (QPalette.ColorRole.Window, t.bg),
        (QPalette.ColorRole.Base, t.bg),
        (QPalette.ColorRole.Text, t.ink),
        (QPalette.ColorRole.WindowText, t.ink),
        (QPalette.ColorRole.Highlight, t.chip_on),
        (QPalette.ColorRole.HighlightedText, t.chip_on_fg),
    ):
        pal.setColor(role, QColor(value))
    app.setPalette(pal)
    app.setStyleSheet(stylesheet(t))
    return t
