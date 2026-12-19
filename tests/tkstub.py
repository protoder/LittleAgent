"""Заглушка tkinter для дымовых тестов GUI-логики в среде без tkinter/дисплея.
Она НЕ проверяет внешний вид — только то, что код интерфейса импортируется, строится и логика вкладок работает."""
import sys
import types


class TclError(Exception):
    pass


class W:
    def __init__(self, *a, **k):
        self.kw = dict(k)
        self._children = []

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return lambda *a, **k: None

    def configure(self, **k):
        self.kw.update(k)
    config = configure

    def cget(self, k):
        return self.kw.get(k, "normal")

    def __setitem__(self, k, v):
        self.kw[k] = v

    def winfo_width(self): return 800
    def winfo_height(self): return 90
    def winfo_reqwidth(self): return 300
    def winfo_reqheight(self): return 200
    def winfo_rootx(self): return 100
    def winfo_rooty(self): return 100
    def winfo_vrootx(self): return 0
    def winfo_vrooty(self): return 0
    def winfo_vrootwidth(self): return 1920
    def winfo_vrootheight(self): return 1080
    def winfo_toplevel(self): return self
    def winfo_children(self): return list(self._children)
    def winfo_fpixels(self, s): return 96.0
    def state(self, *a): return "normal"
    def geometry(self, *a): return "1150x780+385+150"
    def curselection(self): return ()
    def selection(self): return ()
    def get(self, *a): return ""
    def tabs(self): return ()
    def select(self, *a): return ""
    def index(self, *a): return 0
    def clipboard_get(self): raise TclError("empty")


class Var:
    def __init__(self, master=None, value=None, **k):
        self._v = value if value is not None else self._default()

    def _default(self): return ""
    def get(self): return self._v
    def set(self, v): self._v = v
    def trace_add(self, *a): pass


class StringVar(Var): pass
class IntVar(Var):
    def _default(self): return 0
class DoubleVar(Var):
    def _default(self): return 0.0
class BooleanVar(Var):
    def _default(self): return False


class Text(W):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self._t = ""

    def insert(self, idx, s, *tags): self._t = (self._t + s) if idx != "1.0" or not self._t else s + self._t
    def delete(self, *a): self._t = ""
    def get(self, *a): return self._t


class Treeview(W):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.items, self._sel, self._n = {}, (), 0

    def insert(self, parent, index, iid=None, **kw):
        self._n += 1
        iid = iid or f"I{self._n}"
        self.items[iid] = kw
        return iid

    def delete(self, *ids):
        for i in ids:
            self.items.pop(i, None)

    def item(self, iid, option=None, **kw):
        self.items[iid].update(kw)
        return self.items[iid].get(option) if option else None

    def get_children(self, *a): return tuple(self.items)
    def selection(self): return self._sel
    def selection_set(self, x): self._sel = (x,) if isinstance(x, str) else tuple(x)


class Listbox(W):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.items = []

    def insert(self, i, s): self.items.append(s)
    def get(self, a, b=None): return tuple(self.items)
    def delete(self, *a): self.items.clear()


class Tk(W):
    def __init__(self, *a, **k):
        super().__init__()
        self.tk = W()
        self._clip = ""

    def after(self, *a, **k): return "after#1"
    def mainloop(self): pass
    def destroy(self): self.destroyed = True
    def clipboard_clear(self): self._clip = ""
    def clipboard_append(self, s): self._clip += s
    def clipboard_get(self): return self._clip


class Style(W):
    def theme_names(self): return ("vista",)


class Messages:
    calls = []

    @classmethod
    def rec(cls, kind, ret=None):
        def f(*a, **k):
            cls.calls.append((kind, a))
            return ret
        return f


def install():
    """Подставляет заглушки в sys.modules (только если настоящего tkinter нет)."""
    tk = types.ModuleType("tkinter")
    ttk = types.ModuleType("tkinter.ttk")
    mb = types.ModuleType("tkinter.messagebox")
    fd = types.ModuleType("tkinter.filedialog")
    for n in ("Toplevel", "Canvas", "Menu", "PhotoImage", "Frame", "Label", "Button", "Entry", "Scrollbar"):
        setattr(tk, n, type(n, (W,), {}))
    tk.Tk, tk.Text, tk.Listbox, tk.TclError = Tk, Text, Listbox, TclError
    tk.StringVar, tk.IntVar, tk.DoubleVar, tk.BooleanVar = StringVar, IntVar, DoubleVar, BooleanVar
    tk.Misc = W
    for n in ("Frame", "Label", "Button", "Entry", "Combobox", "Spinbox", "Scale", "Notebook", "PanedWindow", "Progressbar",
              "Scrollbar", "LabelFrame", "Checkbutton", "Radiobutton", "Separator"):
        setattr(ttk, n, type(n, (W,), {}))
    ttk.Treeview, ttk.Style = Treeview, Style
    for n in ("showinfo", "showerror", "showwarning"):
        setattr(mb, n, Messages.rec(n))
    for n in ("askyesno", "askyesnocancel", "askokcancel"):
        setattr(mb, n, Messages.rec(n, True))
    fd.askopenfilename = fd.asksaveasfilename = fd.askdirectory = lambda **k: ""
    fd.askopenfilenames = lambda **k: ()
    tk.ttk, tk.messagebox, tk.filedialog = ttk, mb, fd
    sys.modules.update({"tkinter": tk, "tkinter.ttk": ttk, "tkinter.messagebox": mb, "tkinter.filedialog": fd})
    return tk
