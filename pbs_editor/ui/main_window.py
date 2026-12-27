from __future__ import annotations


from PyQt6.QtCore import QSettings, Qt, QTimer
from PyQt6.QtGui import QAction, QKeySequence
from PyQt6.QtWidgets import (QApplication, QCheckBox, QDockWidget, QFileDialog, QMainWindow, QMenu, QMessageBox,
                             QTabBar, QTabWidget, QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
                             QWidget)

from ..help import help_html
from ..validation import ERROR, validate_file
from ..workspace import Workspace, find_pbs_folder
from .help_popup import HelpButton, HelpPopup
from .page import EditorPage, KindTab

SB = QMessageBox.StandardButton


class MainWindow(QMainWindow):
    def __init__(self, settings: QSettings | None = None):
        super().__init__()
        self.settings = settings or QSettings("PBSEditor", "PBSEditor")
        self.workspace = Workspace()
        self.resize(1450, 880)

        self.tabs = QTabWidget()
        self.tabs.setUsesScrollButtons(True)
        self.tabs.currentChanged.connect(self._tab_changed)
        self.help = HelpPopup(self)
        self.tab_menu = QMenu(self)
        self.tab_menu.aboutToShow.connect(self._fill_tab_menu)
        button = QToolButton(text="All tabs", popupMode=QToolButton.ToolButtonPopupMode.InstantPopup)
        button.setMenu(self.tab_menu)
        self.tabs.setCornerWidget(button)
        self.setCentralWidget(self.tabs)

        self.issue_tree = QTreeWidget(rootIsDecorated=False)
        self.issue_tree.setHeaderLabels(["Severity", "File", "Entry", "Property", "Problem"])
        for i, width in enumerate((75, 170, 170, 130)):
            self.issue_tree.setColumnWidth(i, width)
        self.issue_tree.itemDoubleClicked.connect(self._go_to_issue)
        self.all_files = QCheckBox("Check all files, not just this one")
        self.all_files.toggled.connect(self._show_issues)
        panel = QWidget()
        box = QVBoxLayout(panel)
        box.setContentsMargins(4, 0, 4, 4)
        box.addWidget(self.all_files)
        box.addWidget(self.issue_tree)
        self.issue_dock = QDockWidget("Problems", self, objectName="Problems")
        self.issue_dock.setWidget(panel)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self.issue_dock)
        self.resizeDocks([self.issue_dock], [160], Qt.Orientation.Vertical)
        self._shown_issues = []

        self._build_actions()
        if geometry := self.settings.value("geometry"):
            self.restoreGeometry(geometry)
        self._update_actions()

    def _build_actions(self):
        def act(menu, text, slot, key=None, toolbar=False):
            a = QAction(text, self)
            a.triggered.connect(lambda: slot())
            if key:
                a.setShortcut(QKeySequence(key))
            menu.addAction(a)
            if toolbar:
                bar.addAction(a)
            return a

        def on_page(method, *args):
            return lambda: self.page and getattr(self.page, method)(*args)

        bar = self.addToolBar("Main")
        bar.setObjectName("Main")
        file, edit, view, help_ = (self.menuBar().addMenu(t) for t in ("&File", "&Edit", "&View", "&Help"))
        act(file, "Open folder...", self.open_folder_dialog, "Ctrl+O", True)
        act(file, "Reload from disk", self.reload, "F5")
        file.addSeparator()
        self.save_action = act(file, "Save", self.save, "Ctrl+S", True)
        self.save_all_action = act(file, "Save all", self.save_all, "Ctrl+Shift+S", True)
        file.addSeparator()
        act(file, "Exit", self.close)
        bar.addSeparator()
        self.undo_action = act(edit, "Undo", on_page("undo_redo", True), "Ctrl+Z", True)
        self.redo_action = act(edit, "Redo", on_page("undo_redo", False), "Ctrl+Y", True)
        self.redo_action.setShortcuts([QKeySequence("Ctrl+Y"), QKeySequence("Ctrl+Shift+Z")])
        edit.addSeparator()
        bar.addSeparator()
        act(edit, "Add...", on_page("add"), "Ctrl+N", True)
        act(edit, "Duplicate...", on_page("add", True), "Ctrl+D", True)
        act(edit, "Delete selected", on_page("delete"), "Ctrl+Del", True)
        edit.addSeparator()
        act(edit, "Find", lambda: self.page and (self.page.search.setFocus(),
                                                 self.page.search.selectAll()), "Ctrl+F")
        act(view, "Sort in file order", lambda: self.page and self.page.table.sortByColumn(
            -1, Qt.SortOrder.AscendingOrder))
        act(view, "Next tab", lambda: self._step_tab(1), "Ctrl+PgDown")
        act(view, "Previous tab", lambda: self._step_tab(-1), "Ctrl+PgUp")
        view.addAction(self.issue_dock.toggleViewAction())
        act(help_, "Help for this tab", self.toggle_help, "F1")

    # ---- tabs ------------------------------------------------------------------
    @property
    def tab(self) -> KindTab | None:
        return self.tabs.currentWidget()

    @property
    def page(self) -> EditorPage | None:
        return self.tab.page() if self.tab else None

    def go_to(self, file, section=None) -> EditorPage:
        """Show a file, and an entry in it."""
        for i in range(self.tabs.count()):
            if file in self.tabs.widget(i).files:
                self.tabs.widget(i).show_file(file)
                self.tabs.setCurrentIndex(i)
        self._refresh_page()
        if section is not None:
            self.page.select(section)
        return self.page

    def show_kind(self, kind: str) -> EditorPage:
        return self.go_to(self.workspace.kinds()[kind][0])

    def _step_tab(self, step):
        if self.tabs.count():
            self.tabs.setCurrentIndex((self.tabs.currentIndex() + step) % self.tabs.count())

    def _fill_tab_menu(self):
        self.tab_menu.clear()
        for i in range(self.tabs.count()):
            self.tab_menu.addAction(self.tabs.tabText(i), lambda i=i: self.tabs.setCurrentIndex(i))

    def _add_tab(self, tab: KindTab):
        spec = tab.files[0].spec
        i, refs = self.tabs.addTab(tab, spec.title), self.workspace.refs
        tab.help_button = HelpButton(self.help, lambda: help_html(spec.kind, refs))
        self.tabs.tabBar().setTabButton(i, QTabBar.ButtonPosition.RightSide, tab.help_button)

    def toggle_help(self):
        if self.help.isVisible():
            self.help.hide()
        elif self.tab:
            self.help.open(self.tab.help_button)

    def _tab_changed(self, _index=None):
        self.help.hide()
        old = getattr(self, "_last_tab", None)
        if old is not None and old is not self.tab and (page := old.pages.get(id(old.current))):
            page.commit()
        self._last_tab = self.tab
        self._refresh_page()

    def _refresh_page(self):
        if self.tab:
            self.workspace.refs.refresh()
            self.page.refresh()
        self._update_actions()

    def _connect_page(self, page: EditorPage):
        page.rejected.connect(self.reject_input)
        page.edited.connect(self._refresh_page)
        page.issues_changed.connect(self._show_issues)

    # ---- opening and saving ------------------------------------------------------
    def open_folder_dialog(self):
        folder = QFileDialog.getExistingDirectory(
            self, "Choose your game's folder (or its PBS folder)", self.settings.value("folder", ""))
        if folder:
            self.open_folder(folder)

    def open_folder(self, folder) -> bool:
        if not self._confirm_discard():
            return False
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            workspace = Workspace(find_pbs_folder(folder))
        except OSError as e:
            return self._error("Can't open folder", e)
        finally:
            QApplication.restoreOverrideCursor()
        kinds = workspace.kinds()
        if not set(kinds) - {"other"}:
            return self._error("No PBS files", f"There are no PBS files in {workspace.folder}.")
        self._load(workspace, kinds)
        self.settings.setValue("folder", str(workspace.folder))
        if not workspace.game.from_scripts:
            self.statusBar().showMessage(
                "Data/Scripts.rxdata wasn't found, so dropdowns use stock v22 values.", 10000)
        return True

    def _load(self, workspace, kinds):
        self.tabs.blockSignals(True)
        self.help.hide()
        self.help.button = None
        self._last_tab = None
        while self.tabs.count():
            old = self.tabs.widget(0)
            self.tabs.removeTab(0)
            old.deleteLater()
        self.workspace.silence()
        self.workspace = workspace
        for files in kinds.values():
            self._add_tab(KindTab(files, workspace, self._connect_page))
        for f in workspace.files:
            f.state.undo_stack.indexChanged.connect(self._update_actions)
            f.state.undo_stack.cleanChanged.connect(self._update_actions)
            f.state.renamed.connect(lambda old, new, f=f: QTimer.singleShot(
                0, lambda: self.offer_rename(f, old, new)))
        for tab in (self.tabs.widget(i) for i in range(self.tabs.count())):
            tab.page_changed.connect(self._refresh_page)
        self.tabs.blockSignals(False)
        self.tabs.setCurrentIndex(0)
        self._tab_changed()

    def reload(self):
        if self.workspace.folder:
            tab, name = self.tabs.currentIndex(), self.tab.current.name
            if self.open_folder(self.workspace.folder) and tab < self.tabs.count():
                file = next((f for f in self.tabs.widget(tab).files if f.name == name), None)
                self.go_to(file or self.tabs.widget(tab).current)

    def save(self) -> bool:
        return bool(self.page) and self._save([self.tab.current])

    def save_all(self) -> bool:
        return self._save(None)

    def _save(self, files) -> bool:
        if self.page and not self.page.commit():
            return False
        if files is None:
            files = self.workspace.unsaved()
        files = [f for f in files if not f.error]
        saved = []
        for f in files:
            if f.changed_on_disk and QMessageBox.warning(
                    self, "File changed", f"{f.path.name} was changed by another program since it was "
                    "opened. Overwrite it?", SB.Yes | SB.No, SB.No) != SB.Yes:
                return False
            try:
                f.save()
            except OSError as e:
                return self._error(f"Can't save {f.path.name}", e)
            saved.append(f)
        self.workspace.refs.refresh()
        errors = sum(i.severity == ERROR for f in saved for i in validate_file(f, self.workspace.refs))
        names = ", ".join(f.path.name for f in saved[:4]) + (", ..." if len(saved) > 4 else "")
        self.statusBar().showMessage(
            (f"Saved {names}" if saved else "Nothing to save")
            + (f" - {errors} error(s) left, see Problems" if errors else ""), 8000)
        self._update_actions()
        return True

    def _confirm_discard(self) -> bool:
        if self.page:
            self.page.commit()
        unsaved = self.workspace.unsaved()
        if not unsaved:
            return True
        names = "\n".join(f.path.name for f in unsaved[:12]) + ("\n..." if len(unsaved) > 12 else "")
        answer = QMessageBox.question(self, "Unsaved changes", f"Save changes to these files?\n\n{names}",
                                      SB.Save | SB.Discard | SB.Cancel, SB.Save)
        return self.save_all() if answer == SB.Save else answer == SB.Discard

    def closeEvent(self, event):
        if self._confirm_discard():
            self.settings.setValue("geometry", self.saveGeometry())
            self.workspace.silence()
            event.accept()
        else:
            event.ignore()

    # ---- renaming everywhere -------------------------------------------------------
    def offer_rename(self, file, old, new):
        """After an ID changed, offer to update everything that still uses the old one."""
        refs, kind = self.workspace.refs, file.spec.kind
        uses = refs.uses(kind, old)
        if not uses:
            return
        files = list(dict.fromkeys(f for f, _, _ in uses))
        listing = "\n".join(f"{f.name}: {sum(u[0] is f for u in uses)}" for f in files[:15])
        hidden = [f.name for f in files if not f.spec.tab]
        note = (f"\n\n{', '.join(hidden)} can't be undone, as there is no tab for it. Rename {new} back "
                "to change it back.") if hidden else ""
        if QMessageBox.question(
                self, "Update other files?", f"{old} is now {new}. These files still use {old}:\n\n"
                f"{listing}\n\nChange it there too? You can still undo this in each tab, and nothing is "
                f"saved until you save.{note}", SB.Yes | SB.No, SB.Yes) != SB.Yes:
            return
        for f in files:
            f.state.replace_refs(kind, old, new, self.workspace.game)
        self._refresh_page()
        self.statusBar().showMessage(f"Updated {len(uses)} entries in {len(files)} file(s). Use Save all "
                                     "to save them.", 10000)

    # ---- status ----------------------------------------------------------------------
    def _update_actions(self, *_):
        unsaved = self.workspace.unsaved()
        self.setWindowTitle(f"{self.workspace.folder or 'No folder open'}[*] - PBS Editor")
        self.setWindowModified(bool(unsaved))
        self.save_all_action.setEnabled(bool(unsaved))
        for i in range(self.tabs.count()):
            tab = self.tabs.widget(i)
            star = any(f in unsaved for f in tab.files)
            title = tab.files[0].spec.title + (" *" if star else "")
            if self.tabs.tabText(i) != title:
                self.tabs.setTabText(i, title)
            tab.show_file_names()
        stack = self.tab.current.state.undo_stack if self.tab else None
        self.save_action.setEnabled(bool(stack) and not stack.isClean())
        self.undo_action.setEnabled(bool(stack) and stack.canUndo())
        self.redo_action.setEnabled(bool(stack) and stack.canRedo())
        if stack:
            self.undo_action.setToolTip(f"Undo {stack.undoText()}".strip())
            self.redo_action.setToolTip(f"Redo {stack.redoText()}".strip())

    def _show_issues(self, *_):
        if not self.page:
            return
        if self.all_files.isChecked():
            shown = [(f, i) for f in self.workspace.files
                     for i in validate_file(f, self.workspace.refs)]
        else:
            shown = [(self.page.file, i) for i in self.page.issues]
        shown.sort(key=lambda fi: fi[1].severity != ERROR)
        self._shown_issues = shown
        self.issue_tree.clear()
        self.issue_tree.addTopLevelItems([
            QTreeWidgetItem([i.severity, f.name, i.section.id if i.section else "", i.key, i.message])
            for f, i in shown[:2000]])
        self.issue_dock.setWindowTitle(f"Problems ({len(shown)})")

    def _go_to_issue(self, item):
        file, issue = self._shown_issues[self.issue_tree.indexOfTopLevelItem(item)]
        self.go_to(file, issue.section)

    def reject_input(self, message):
        QApplication.beep()
        self.statusBar().showMessage(message, 8000)

    def _error(self, title, message) -> bool:
        QMessageBox.critical(self, title, str(message))
        return False
