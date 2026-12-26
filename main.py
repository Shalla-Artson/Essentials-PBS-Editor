"""Start the editor:  python main.py [game folder or PBS folder]"""
import sys
import traceback
from pathlib import Path

from PyQt6.QtWidgets import QApplication, QMessageBox

from pbs_editor.ui.main_window import MainWindow


def show_error(kind, error, trace) -> None:
    """Without this, PyQt closes the app on an unexpected error and unsaved work is lost."""
    text = "".join(traceback.format_exception(kind, error, trace))
    if sys.stderr:      # None in a windowed .exe
        sys.stderr.write(text)
    box = QMessageBox(QMessageBox.Icon.Critical, "Unexpected error",
                      "Something went wrong. Your files are still open, so save your work and restart "
                      "the editor.")
    box.setDetailedText(text)
    box.exec()


def main() -> int:
    app = QApplication(sys.argv)
    sys.excepthook = show_error
    app.setStyle("Fusion")
    window = MainWindow()
    window.show()
    if len(sys.argv) > 1:
        path = Path(sys.argv[1])
        window.open_folder(path if path.is_dir() else path.parent)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
