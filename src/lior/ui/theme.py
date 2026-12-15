"""Dark obsidian workstation stylesheet and design tokens for LIOR."""

from __future__ import annotations

STYLESHEET = """
QMainWindow, QWidget {
    background-color: #0B0E14;
    color: #E6EDF7;
    font-family: "Segoe UI", "Inter", sans-serif;
    font-size: 13px;
}

QLabel, QCheckBox {
    background-color: transparent;
}

QFrame#Sidebar {
    background-color: #0F141E;
    border-right: 1px solid #1C2434;
}

QFrame#TopBar {
    background-color: #0F141E;
    border-bottom: 1px solid #1C2434;
}

QFrame#Card, QFrame#StatusCard {
    background-color: #131926;
    border: 1px solid #1E283A;
    border-radius: 10px;
}

QFrame#BannerWarning {
    background-color: #211A0E;
    border: 1px solid #594114;
    border-radius: 8px;
}

QFrame#BannerError {
    background-color: #241216;
    border: 1px solid #63242D;
    border-radius: 8px;
}

QFrame#BannerSuccess {
    background-color: #0F221E;
    border: 1px solid #1E5448;
    border-radius: 8px;
}

QLabel#BrandTitle {
    font-size: 18px;
    font-weight: 700;
    letter-spacing: 2px;
    color: #F3F7FF;
}

QLabel#BrandSubtitle {
    font-size: 11px;
    color: #7E8BA3;
}

QLabel#PageTitle {
    font-size: 20px;
    font-weight: 600;
    color: #F3F7FF;
}

QLabel#SectionHeading {
    font-size: 14px;
    font-weight: 600;
    color: #DCE6F7;
}

QLabel#MutedText {
    color: #8D9BB0;
}

QLabel#BadgeLocal {
    background-color: #112A25;
    color: #34D399;
    border: 1px solid #1F5146;
    border-radius: 10px;
    padding: 3px 10px;
    font-size: 11px;
    font-weight: 600;
}

QLabel#BadgeCloud {
    background-color: #152238;
    color: #60A5FA;
    border: 1px solid #264270;
    border-radius: 10px;
    padding: 3px 10px;
    font-size: 11px;
    font-weight: 600;
}

QLabel#BadgePlanned {
    background-color: #1B202C;
    color: #9AA6BA;
    border: 1px solid #2D3648;
    border-radius: 9px;
    padding: 2px 8px;
    font-size: 10px;
    font-weight: 600;
}

QPushButton#NavButton {
    background-color: transparent;
    color: #9AA6BA;
    border: 1px solid transparent;
    border-radius: 8px;
    padding: 9px 12px;
    text-align: left;
    font-size: 13px;
}

QPushButton#NavButton:hover {
    background-color: #171F2E;
    color: #E6EDF7;
}

QPushButton#NavButton[active="true"] {
    background-color: #19263D;
    color: #FFFFFF;
    border: 1px solid #2D4A7C;
    font-weight: 600;
}

QPushButton#NavButton[planned="true"] {
    color: #6B768B;
}

QPushButton#PrimaryButton {
    background-color: #2563EB;
    color: #FFFFFF;
    border: 1px solid #3B82F6;
    border-radius: 7px;
    padding: 8px 16px;
    font-weight: 600;
}

QPushButton#PrimaryButton:hover {
    background-color: #1D4ED8;
}

QPushButton#PrimaryButton:disabled {
    background-color: #1E293B;
    border-color: #283548;
    color: #64748B;
}

QPushButton#SecondaryButton {
    background-color: #161D2B;
    color: #DCE6F7;
    border: 1px solid #273349;
    border-radius: 7px;
    padding: 7px 14px;
}

QPushButton#SecondaryButton:hover {
    background-color: #1D2638;
    border-color: #364766;
}

QPushButton#DangerButton {
    background-color: #3A181D;
    color: #FCA5A5;
    border: 1px solid #7F2D36;
    border-radius: 7px;
    padding: 7px 14px;
    font-weight: 600;
}

QPushButton#DangerButton:hover {
    background-color: #4D1E25;
}

QLineEdit, QPlainTextEdit, QTextEdit, QComboBox, QSpinBox, QDoubleSpinBox {
    background-color: #0E131D;
    color: #E6EDF7;
    border: 1px solid #243044;
    border-radius: 7px;
    padding: 7px 10px;
    selection-background-color: #2563EB;
}

QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {
    border: 1px solid #4F8CFF;
}

QComboBox QAbstractItemView {
    background-color: #121824;
    color: #E6EDF7;
    border: 1px solid #273349;
    selection-background-color: #2563EB;
}

QTabWidget::pane {
    border: 1px solid #1E283A;
    border-radius: 8px;
    background-color: #111622;
    top: -1px;
}

QTabBar::tab {
    background-color: #0F141E;
    color: #8D9BB0;
    border: 1px solid #1E283A;
    border-bottom: none;
    padding: 8px 16px;
    margin-right: 4px;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
}

QTabBar::tab:selected {
    background-color: #151C2B;
    color: #F3F7FF;
    font-weight: 600;
}

QTableWidget, QTreeWidget {
    background-color: #0E131D;
    alternate-background-color: #121824;
    border: 1px solid #1E283A;
    border-radius: 8px;
    gridline-color: #1A2333;
}

QHeaderView::section {
    background-color: #141B29;
    color: #9FB0C7;
    border: none;
    border-bottom: 1px solid #243044;
    padding: 7px 10px;
    font-weight: 600;
}

QScrollBar:vertical {
    background: #0B0E14;
    width: 10px;
    margin: 0;
}

QScrollBar::handle:vertical {
    background: #243044;
    border-radius: 5px;
    min-height: 24px;
}

QScrollBar::handle:vertical:hover {
    background: #354764;
}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}
"""
