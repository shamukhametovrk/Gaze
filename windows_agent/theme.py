"""Dark desktop theme shared by the connection and collection controls."""
from tkinter import ttk

BACKGROUND = "#151620"
PANEL = "#242532"
TEXT = "#efe8dd"
MUTED = "#bdbdcc"
ACCENT = "#d02752"


def apply_theme(root):
    root.configure(background=BACKGROUND)
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(".", background=BACKGROUND, foreground=TEXT,
                    font=("Segoe UI", 10), focuscolor="#ff8194")
    style.configure("Brand.TLabel", font=("Segoe UI", 20, "bold italic"))
    style.configure("Muted.TLabel", foreground=MUTED, font=("Segoe UI", 9))
    style.configure("Panel.TFrame", background=PANEL)
    style.configure("Status.TLabel", background=PANEL, font=("Segoe UI", 11, "bold"))
    style.configure("Queue.TLabel", background=PANEL, foreground=MUTED, font=("Segoe UI", 9))
    for name, normal, hover in (
        ("TButton", "#303141", "#414359"),
        ("Primary.TButton", ACCENT, "#e23160"),
    ):
        style.configure(name, background=normal, borderwidth=0, padding=(12, 7),
                        foreground="white", font=("Segoe UI", 10, "bold"))
        style.map(name, background=[("disabled", PANEL), ("pressed", "#87203e"), ("active", hover)],
                  foreground=[("disabled", "#9696a6")])
    for name in ("TEntry", "TCombobox"):
        style.configure(name, padding=6, fieldbackground=PANEL, insertcolor=TEXT,
                        arrowcolor=TEXT, bordercolor="#494a5d", lightcolor=PANEL, darkcolor=PANEL)
        style.map(name, fieldbackground=[("disabled", BACKGROUND), ("readonly", PANEL)],
                  foreground=[("disabled", MUTED), ("readonly", TEXT)],
                  bordercolor=[("focus", "#ff8194")])
    style.map("TCheckbutton", background=[("active", BACKGROUND)],
              indicatorbackground=[("selected", "#ff8194"), ("!selected", PANEL)])
    root.option_add("*TCombobox*Listbox.background", PANEL)
    root.option_add("*TCombobox*Listbox.foreground", TEXT)
    root.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
