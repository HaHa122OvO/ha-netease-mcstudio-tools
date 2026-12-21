"""桌面视图使用的 Qt 控件和系统对话框。"""

from pathlib import Path
from types import SimpleNamespace

from . import qt_controls as controls
from .qt_core import G, W, BooleanVar, DoubleVar, Font, Frame, IntVar, Root, Variable, Window, application, pil_pixmap
from .qt_text import Text
from .qt_views import Canvas, Listbox, Notebook, Treeview


class FileDialog:
    @staticmethod
    def selection(mode, *, parent=None, title="", initialdir="", initialfile="", filetypes=(), defaultextension="", **options):
        filters = ";;".join(f"{name} ({' '.join(pattern) if isinstance(pattern, (list, tuple)) else pattern})"
                            for name, pattern in filetypes)
        location = str(Path(initialdir) / initialfile) if initialfile else str(initialdir)
        if mode == "directory":
            return W.QFileDialog.getExistingDirectory(parent, title, location)
        choose = {"open": W.QFileDialog.getOpenFileName, "multiple": W.QFileDialog.getOpenFileNames,
                  "save": W.QFileDialog.getSaveFileName}[mode]
        result, _ = choose(parent, title, location, filters)
        if mode == "save" and result and defaultextension and not Path(result).suffix:
            result += "." + defaultextension.lstrip(".")
        return tuple(result) if mode == "multiple" else result

    def askopenfilename(self, **options):
        return self.selection("open", **options)

    def askopenfilenames(self, **options):
        return self.selection("multiple", **options)

    def asksaveasfilename(self, **options):
        return self.selection("save", **options)

    def askdirectory(self, **options):
        return self.selection("directory", **options)


class MessageBox:
    def showinfo(self, title, message, *, parent=None, **options):
        return W.QMessageBox.information(parent, title, message)

    def showwarning(self, title, message, *, parent=None, **options):
        return W.QMessageBox.warning(parent, title, message)

    def showerror(self, title, message, *, parent=None, **options):
        return W.QMessageBox.critical(parent, title, message)

    def askyesno(self, title, message, *, parent=None, default=None, **options):
        yes, no = W.QMessageBox.Yes, W.QMessageBox.No
        return W.QMessageBox.question(parent, title, message, yes | no, yes if default == "yes" else no) == yes

    def askokcancel(self, title, message, *, parent=None, **options):
        ok, cancel = W.QMessageBox.Ok, W.QMessageBox.Cancel
        return W.QMessageBox.question(parent, title, message, ok | cancel, cancel) == ok

    def askyesnocancel(self, title, message, *, parent=None, **options):
        yes, no, cancel = W.QMessageBox.Yes, W.QMessageBox.No, W.QMessageBox.Cancel
        answer = W.QMessageBox.question(parent, title, message, yes | no | cancel, cancel)
        return {yes: True, no: False, cancel: None}[answer]


def askcolor(color=None, *, parent=None, title="", initialcolor=None, **options):
    value = W.QColorDialog.getColor(G.QColor(initialcolor or color or "#ffffff"), parent,
                                    title or "选择颜色", W.QColorDialog.DontUseNativeDialog)
    return (value.getRgb()[:3], value.name()) if value.isValid() else (None, None)


font = SimpleNamespace(Font=Font)
filedialog = FileDialog()
messagebox = MessageBox()
colorchooser = SimpleNamespace(askcolor=askcolor)

ui = SimpleNamespace(Root=Root, Toplevel=Window, Frame=Frame, Canvas=Canvas, Listbox=Listbox, Text=Text,
                     Label=controls.Label, Button=controls.Button, Entry=controls.Entry, Checkbutton=controls.Checkbutton,
                     Radiobutton=controls.Radiobutton, PanedWindow=controls.PanedWindow, BooleanVar=BooleanVar,
                     StringVar=Variable, DoubleVar=DoubleVar, IntVar=IntVar, UiError=(RuntimeError, ValueError))
themed = SimpleNamespace(Frame=controls.ThemedFrame, Label=controls.Label, Button=controls.Button, Checkbutton=controls.Checkbutton,
                         Radiobutton=controls.Radiobutton, Entry=controls.Entry, Combobox=controls.Combobox,
                         Spinbox=controls.Spinbox, Scrollbar=controls.Scrollbar, Scale=controls.Scale,
                         Progressbar=controls.Progressbar, Panedwindow=controls.PanedWindow, LabelFrame=controls.LabelFrame,
                         Separator=controls.Separator, Treeview=Treeview, Notebook=Notebook)

