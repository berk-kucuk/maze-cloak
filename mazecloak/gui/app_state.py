from PyQt6.QtCore import QObject, Qt, pyqtSignal
from PyQt6.QtWidgets import QApplication, QComboBox

from mazecloak.gui.i18n import LANGUAGES, SYSTEM, is_rtl, resolve
from mazecloak.gui.i18n import t as _t


def apply_layout_direction(lang: str) -> None:
    """Arabic and Persian read right to left: mirror the whole window."""
    app = QApplication.instance()
    if app is not None:
        app.setLayoutDirection(Qt.LayoutDirection.RightToLeft if is_rtl(lang)
                               else Qt.LayoutDirection.LeftToRight)


def fill_language_combo(combo: QComboBox) -> None:
    """"System default" first, then the website's languages in its order, a
    separator between scripts. Item 0's text is set by retranslate_combo."""
    combo.addItem("System default", SYSTEM)
    combo.insertSeparator(combo.count())
    group = None
    for code, native, _english, script in LANGUAGES:
        if group is not None and script != group:
            combo.insertSeparator(combo.count())
        group = script
        combo.addItem(native, code)
    combo.setMaxVisibleItems(len(LANGUAGES) + 6)


def retranslate_combo(combo: QComboBox, state: "AppState") -> None:
    """Translate "System default" and select the current choice."""
    combo.blockSignals(True)
    combo.setItemText(0, state.t("lang_system"))
    combo.setCurrentIndex(max(0, combo.findData(state.setting)))
    combo.blockSignals(False)


class AppState(QObject):
    theme_changed = pyqtSignal(str)     # "dark" | "light"
    language_changed = pyqtSignal(str)  # the language now shown

    def __init__(self, theme: str = "dark", language: str = SYSTEM):
        super().__init__()
        self.theme = theme
        self.setting = language            # "system" or a code: what was chosen
        self.language = resolve(language)  # what is shown
        apply_layout_direction(self.language)

    def set_theme(self, theme: str) -> None:
        if theme != self.theme:
            self.theme = theme
            self.theme_changed.emit(theme)

    def set_language(self, setting: str) -> None:
        """Take a choice ("system" or a code); emits when either it or the
        language shown changes, so both combos follow."""
        lang = resolve(setting)
        if setting == self.setting and lang == self.language:
            return
        self.setting = setting
        self.language = lang
        apply_layout_direction(lang)
        self.language_changed.emit(lang)

    def toggle_theme(self) -> None:
        self.set_theme("light" if self.theme == "dark" else "dark")

    def t(self, key: str) -> str:
        return _t(key, self.language)
