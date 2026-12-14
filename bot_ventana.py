"""TALOS — la app. Una sola ventana: los chats del bot de WhatsApp y la consola de TALOS.

Abierta desde el acceso directo (pythonw bot_ventana.py), arranca TALOS (jarvis.py) por dentro, sin
ventana negra aparte, y muestra todo lo que antes salia en la consola. Si la cierras, te pregunta si
apagar TALOS o dejarlo trabajando en segundo plano.

Lee lo que pasa en los chats de bot_eventos.jsonl y le manda las ordenes a jarvis.py en bot_comandos.txt
("stop <chat>", "stop_all").
"""
import ctypes
import json
import os
import re
import subprocess
import sys
import time
import tkinter as tk
from tkinter import font as tkfont
from tkinter import messagebox

HERE = os.path.dirname(os.path.abspath(__file__))
if len(sys.argv) > 1 and os.path.isdir(sys.argv[1]):
    HERE = sys.argv[1]
EVENTS = os.path.join(HERE, "bot_eventos.jsonl")
COMMANDS = os.path.join(HERE, "bot_comandos.txt")
CONSOLE = os.path.join(HERE, "consola.log")
PIDFILE = os.path.join(HERE, "talos_pid.txt")
ICON = os.path.join(HERE, "talos.ico")
LOGO = os.path.join(HERE, "talos.png")
NO_WINDOW = 0x08000000

# paleta: la del logo (atardecer neon sobre noche)
BG = "#0d0b14"
RAIL = "#09070f"
SIDE = "#13101c"
SIDE_HOVER = "#1a1626"
SIDE_SEL = "#221c33"
HEAD = "#13101c"
LINE = "#241f33"
TEXT = "#efeaf7"
MUTED = "#9a92ad"
FAINT = "#625a75"
PINK = "#f0468f"
ORANGE = "#ffb35c"
VIOLET = "#9b6bff"
GREEN = "#3ddc97"
RED = "#ff5c6c"
IN_BUBBLE = "#1d1829"
OUT_BUBBLE = "#3a1f45"
NOTE_BG = "#3a2a14"
AVATARS = ["#f0468f", "#9b6bff", "#ff8a5c", "#3ddc97", "#4fb3ff", "#ffb35c", "#d16bff", "#ff6b9a"]


def send(command):
    with open(COMMANDS, "a", encoding="utf-8") as f:
        f.write(command + "\n")


def split_who(who):
    """"Diego in sayago x" -> ("Diego", "sayago x")."""
    person, _, group = (who or "").partition(" in ")
    if person.startswith("chat "):
        person = "Tú (órdenes)"
    return person.strip() or "Chat", group.strip()


def initials(name):
    parts = [p for p in name.replace("(", " ").split() if p[:1].isalnum()]
    return (parts[0][0] + (parts[1][0] if len(parts) > 1 else "")).upper() if parts else "?"


def rounded(canvas, x1, y1, x2, y2, r, **kw):
    r = min(r, (x2 - x1) / 2, (y2 - y1) / 2)
    pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
           x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
    return canvas.create_polygon(pts, smooth=True, **kw)


# ------------------------------------------------------------------ TALOS por dentro

def alive(pid):
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    k = ctypes.windll.kernel32
    handle = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    code = ctypes.c_ulong()
    k.GetExitCodeProcess(handle, ctypes.byref(code))
    k.CloseHandle(handle)
    return code.value == 259  # STILL_ACTIVE


def running_pid():
    try:
        with open(PIDFILE) as f:
            pid = f.read().strip()
        return int(pid) if alive(pid) else None
    except OSError:
        return None


def start_talos():
    """Arranca Ollama (si hace falta) y jarvis.py sin ventana, con su salida en consola.log."""
    flags = NO_WINDOW if os.name == "nt" else 0
    try:
        tasks = subprocess.run(["tasklist"], capture_output=True, text=True, creationflags=flags).stdout.lower()
        if "ollama.exe" not in tasks:
            subprocess.Popen(["ollama", "serve"], creationflags=flags, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
            time.sleep(2)
    except Exception:
        pass
    python = os.path.join(HERE, "venv", "Scripts", "python.exe")
    if not os.path.exists(python):
        python = sys.executable.replace("pythonw.exe", "python.exe")
    env = dict(os.environ, TALOS_APP="1", PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
    log = open(CONSOLE, "w", encoding="utf-8")
    proc = subprocess.Popen([python, "-u", os.path.join(HERE, "talos.py")], cwd=HERE, env=env,
                            stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, creationflags=flags)
    with open(PIDFILE, "w") as f:
        f.write(str(proc.pid))
    return proc.pid


def stop_talos(pid):
    if not pid:
        return
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True,
                           creationflags=NO_WINDOW)
        else:
            os.kill(pid, 9)
    except Exception:
        pass
    try:
        os.remove(PIDFILE)
    except OSError:
        pass


# ------------------------------------------------------------------ chats

class Chat:
    """Un chat: su fila en la lista y sus mensajes."""

    def __init__(self, app, key, who):
        self.app, self.key, self.who = app, key, who
        self.person, self.group = split_who(who) if key != "*" else ("Todos los chats", "")
        self.active = key != "*"
        self.events = []
        self.unread = 0
        self.color = AVATARS[sum(map(ord, self.person)) % len(AVATARS)] if key != "*" else PINK

        self.row = tk.Frame(app.list, bg=SIDE, cursor="hand2", padx=12, pady=10)
        self.row.pack(fill="x")
        self.bar = tk.Frame(self.row, bg=SIDE, width=3)
        self.bar.pack(side="left", fill="y", padx=(0, 10))
        self.avatar = tk.Canvas(self.row, width=42, height=42, bg=SIDE, highlightthickness=0)
        self.avatar.create_oval(1, 1, 41, 41, fill=self.color, outline="")
        self.avatar.create_text(21, 21, text="✦" if key == "*" else initials(self.person), fill="white",
                                font=app.f_avatar)
        self.dot = self.avatar.create_oval(30, 30, 41, 41, fill=GREEN if self.active else SIDE, outline=SIDE,
                                           width=2)
        self.avatar.pack(side="left")
        self.info = tk.Frame(self.row, bg=SIDE)
        self.info.pack(side="left", fill="x", expand=True, padx=(10, 0))
        top = tk.Frame(self.info, bg=SIDE)
        top.pack(fill="x")
        self.title = tk.Label(top, text=self.person, bg=SIDE, fg=TEXT, font=app.f_bold, anchor="w")
        self.title.pack(side="left")
        self.badge = tk.Label(top, text="", bg=SIDE, fg="white", font=app.f_tiny)
        self.badge.pack(side="right")
        self.top = top
        self.sub = tk.Label(self.info, text=self.group or ("todo lo que pasa" if key == "*" else "chat privado"),
                            bg=SIDE, fg=MUTED, font=app.f_small, anchor="w")
        self.sub.pack(fill="x")
        for w in (self.row, self.avatar, self.info, self.title, self.sub, top, self.badge):
            w.bind("<Button-1>", lambda e: app.show(self))
            w.bind("<Enter>", lambda e: self.paint(hover=True))
            w.bind("<Leave>", lambda e: self.paint())

    def paint(self, hover=False):
        selected = self.app.current is self
        color = SIDE_SEL if selected else (SIDE_HOVER if hover else SIDE)
        for w in (self.row, self.title, self.sub, self.avatar, self.info, self.top):
            w.configure(bg=color)
        self.bar.configure(bg=PINK if selected else color)
        self.avatar.itemconfigure(self.dot, fill=GREEN if self.active else color, outline=color)
        if self.unread and not selected:
            self.badge.configure(text=f" {self.unread} ", bg=PINK)
        else:
            self.badge.configure(text="", bg=color)

    def add(self, ev):
        self.events.append(ev)
        kind = ev.get("kind")
        if kind in ("in", "out"):
            who = "Talos: " if kind == "out" else (f"{split_who(ev.get('who'))[0]}: " if self.key == "*" else "")
            preview = (who + ev.get("text", "")).replace("\n", " ")
            self.sub.configure(text=preview[:38] + ("…" if len(preview) > 38 else ""))
            if self.app.current is not self and kind == "in":
                self.unread += 1
        if self.app.current is self and self.app.view == "chats":
            self.app.draw(ev, self)
        self.paint()

    def set_active(self, active):
        self.active = active
        self.paint()
        if self.app.current is self:
            self.app.header(self)


class App:
    def __init__(self):
        try:  # en Windows: logo de TALOS en la barra de tareas (no el de Python)
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("LAJT.Talos")
        except Exception:
            pass
        self.root = tk.Tk()
        self.root.title("TALOS")
        self.root.geometry("1180x740")
        self.root.minsize(860, 520)
        self.root.configure(bg=BG)
        try:
            self.root.iconbitmap(ICON)
        except Exception:
            pass
        base = "Segoe UI" if "Segoe UI" in tkfont.families() else "DejaVu Sans"
        mono = "Cascadia Mono" if "Cascadia Mono" in tkfont.families() else (
            "Consolas" if "Consolas" in tkfont.families() else "DejaVu Sans Mono")
        self.f_text = tkfont.Font(family=base, size=10)
        self.f_bold = tkfont.Font(family=base, size=10, weight="bold")
        self.f_small = tkfont.Font(family=base, size=9)
        self.f_tiny = tkfont.Font(family=base, size=8, weight="bold")
        self.f_title = tkfont.Font(family=base, size=13, weight="bold")
        self.f_brand = tkfont.Font(family=base, size=16, weight="bold")
        self.f_avatar = tkfont.Font(family=base, size=11, weight="bold")
        self.f_mono = tkfont.Font(family=mono, size=9)
        self.f_icon = tkfont.Font(family=base, size=16)

        self.pid = running_pid()
        self.owns = False
        self.view = "chats"
        self.chats = {}
        self.current = None
        self.width = 700
        self.status = {"ia": ("IA", "…", FAINT), "wa": ("WhatsApp", "…", FAINT), "cel": ("Celular", "…", FAINT)}

        self.build()
        self.all = Chat(self, "*", "")
        self.show(self.all)
        if not self.pid:
            self.pid = start_talos()
            self.owns = True
        self.ev_offset = 0
        self.con_offset = 0
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.root.after(200, self.poll)

    # ---------- estructura ----------
    def build(self):
        # barra de iconos (izquierda del todo)
        rail = tk.Frame(self.root, bg=RAIL, width=64)
        rail.pack(side="left", fill="y")
        rail.pack_propagate(False)
        self.logo = None
        try:
            from PIL import Image, ImageTk
            self.logo = ImageTk.PhotoImage(Image.open(LOGO).convert("RGBA").resize((40, 40)))
            tk.Label(rail, image=self.logo, bg=RAIL).pack(pady=(14, 18))
        except Exception:
            tk.Label(rail, text="T", bg=RAIL, fg=PINK, font=self.f_brand).pack(pady=(14, 18))
        self.nav = {}
        for name, icon, tip in (("chats", "💬", "Chats"), ("consola", "⌨", "Consola")):
            b = tk.Label(rail, text=icon, bg=RAIL, fg=MUTED, font=self.f_icon, width=3, pady=8, cursor="hand2")
            b.pack(pady=3)
            b.bind("<Button-1>", lambda e, n=name: self.switch(n))
            tk.Label(rail, text=tip, bg=RAIL, fg=FAINT, font=self.f_tiny).pack()
            self.nav[name] = b
        power = tk.Label(rail, text="⏻", bg=RAIL, fg=FAINT, font=self.f_icon, cursor="hand2", pady=8)
        power.pack(side="bottom", pady=14)
        power.bind("<Button-1>", lambda e: self.on_close(ask=True, quit_only=True))
        power.bind("<Enter>", lambda e: power.configure(fg=RED))
        power.bind("<Leave>", lambda e: power.configure(fg=FAINT))

        # lista de chats
        self.side = tk.Frame(self.root, bg=SIDE, width=300)
        self.side.pack(side="left", fill="y")
        self.side.pack_propagate(False)
        brand = tk.Frame(self.side, bg=SIDE, padx=18, pady=16)
        brand.pack(fill="x")
        tk.Label(brand, text="TALOS", bg=SIDE, fg=TEXT, font=self.f_brand).pack(side="left")
        self.count = tk.Label(brand, text="", bg=SIDE, fg=MUTED, font=self.f_small)
        self.count.pack(side="right")
        self.pills = tk.Frame(self.side, bg=SIDE, padx=16)
        self.pills.pack(fill="x", pady=(0, 12))
        self.pill_labels = {}
        for key in ("ia", "wa", "cel"):
            lab = tk.Label(self.pills, text="", bg=LINE, fg=MUTED, font=self.f_tiny, padx=8, pady=3)
            lab.pack(side="left", padx=(0, 6))
            self.pill_labels[key] = lab
        self.paint_pills()
        tk.Frame(self.side, bg=LINE, height=1).pack(fill="x")
        stop_all = tk.Label(self.side, text="■   Parar todos los chats", bg=SIDE, fg=RED, font=self.f_bold,
                            pady=11, cursor="hand2", highlightthickness=1, highlightbackground=RED)
        stop_all.pack(fill="x", side="bottom", padx=16, pady=16)
        stop_all.bind("<Button-1>", lambda e: send("stop_all"))
        stop_all.bind("<Enter>", lambda e: stop_all.configure(bg=RED, fg="white"))
        stop_all.bind("<Leave>", lambda e: stop_all.configure(bg=SIDE, fg=RED))
        self.list = tk.Frame(self.side, bg=SIDE)
        self.list.pack(fill="both", expand=True, pady=(6, 0))

        # derecha
        self.main = tk.Frame(self.root, bg=BG)
        self.main.pack(side="left", fill="both", expand=True)
        self.head = tk.Frame(self.main, bg=HEAD, height=66, padx=22)
        self.head.pack(fill="x")
        self.head.pack_propagate(False)
        self.h_name = tk.Label(self.head, text="", bg=HEAD, fg=TEXT, font=self.f_title)
        self.h_name.pack(side="left")
        self.h_status = tk.Label(self.head, text="", bg=HEAD, fg=MUTED, font=self.f_small)
        self.h_status.pack(side="left", padx=12, pady=(3, 0))
        self.h_close = tk.Label(self.head, text="✕  Quitar", bg=HEAD, fg=MUTED, font=self.f_small, cursor="hand2",
                                padx=12, pady=6)
        self.h_stop = tk.Label(self.head, text="■  Parar", bg=PINK, fg="white", font=self.f_bold, cursor="hand2",
                               padx=16, pady=6)
        self.h_stop.bind("<Button-1>", lambda e: self.stop_current())
        self.h_close.bind("<Button-1>", lambda e: self.remove_current())
        self.h_tools = tk.Frame(self.head, bg=HEAD)
        self.only_talos = tk.BooleanVar(value=True)
        chk = tk.Checkbutton(self.h_tools, text="Ocultar avisos de WhatsApp", variable=self.only_talos,
                             command=self.redraw_console, bg=HEAD, fg=MUTED, selectcolor=SIDE,
                             activebackground=HEAD, activeforeground=TEXT, font=self.f_small, bd=0)
        chk.pack(side="left")
        tk.Frame(self.main, bg=LINE, height=1).pack(fill="x")

        self.body = tk.Frame(self.main, bg=BG)
        self.body.pack(fill="both", expand=True)
        # mensajes (lienzo con burbujas redondeadas)
        self.chat_box = tk.Frame(self.body, bg=BG)
        self.canvas = tk.Canvas(self.chat_box, bg=BG, highlightthickness=0)
        bar = tk.Scrollbar(self.chat_box, command=self.canvas.yview, width=8, bg=BG, troughcolor=BG, bd=0,
                           activebackground=LINE, relief="flat")
        self.canvas.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.canvas.bind("<Configure>", self.resize)
        # consola
        self.con_box = tk.Frame(self.body, bg=BG)
        self.console = tk.Text(self.con_box, bg=RAIL, fg="#cfc8de", font=self.f_mono, bd=0, wrap="word",
                               padx=16, pady=12, insertbackground=TEXT, highlightthickness=0, state="disabled")
        cbar = tk.Scrollbar(self.con_box, command=self.console.yview, width=8, bg=BG, troughcolor=BG, bd=0)
        self.console.configure(yscrollcommand=cbar.set)
        cbar.pack(side="right", fill="y")
        self.console.pack(side="left", fill="both", expand=True)
        for tag, color in (("err", RED), ("warn", ORANGE), ("bot", "#ff8ac0"), ("ok", GREEN), ("heard", "#7fd4ff"),
                           ("dim", FAINT), ("time", VIOLET)):
            self.console.tag_configure(tag, foreground=color)
        self.con_lines = []

        self.root.bind_all("<MouseWheel>", self.wheel)
        self.root.bind_all("<Button-4>", lambda e: self.scroll(-3))
        self.root.bind_all("<Button-5>", lambda e: self.scroll(3))
        self.switch("chats")

    def wheel(self, e):
        self.scroll(int(-e.delta / 120) * 3)

    def scroll(self, n):
        (self.canvas if self.view == "chats" else self.console).yview_scroll(n, "units")

    def switch(self, view):
        self.view = view
        for name, b in self.nav.items():
            b.configure(fg=PINK if name == view else MUTED, bg=SIDE_SEL if name == view else RAIL)
        self.chat_box.pack_forget()
        self.con_box.pack_forget()
        if view == "chats":
            self.chat_box.pack(fill="both", expand=True)
            self.h_tools.pack_forget()
            self.header(self.current) if self.current else None
            if self.current:
                self.render(self.current)
        else:
            self.con_box.pack(fill="both", expand=True)
            self.h_name.configure(text="Consola")
            self.h_status.configure(text="lo que hace TALOS por dentro", fg=MUTED)
            self.h_stop.pack_forget()
            self.h_close.pack_forget()
            self.h_tools.pack(side="right")
            self.console.see("end")

    def paint_pills(self):
        for key, lab in self.pill_labels.items():
            name, text, color = self.status[key]
            lab.configure(text=f"●  {name}", fg=color)
            lab.tip = f"{name}: {text}"

    # ---------- chats ----------
    def resize(self, e):
        if abs(e.width - self.width) > 20:
            self.width = e.width
            if self.current:
                self.render(self.current)

    def header(self, chat):
        if self.view != "chats":
            return
        self.h_name.configure(text=chat.person + (f"  ·  {chat.group}" if chat.group else ""))
        self.h_stop.pack_forget()
        self.h_close.pack_forget()
        if chat.key == "*":
            self.h_status.configure(text="todo lo que pasa en el bot", fg=MUTED)
            return
        self.h_status.configure(text="● activo" if chat.active else "detenido", fg=GREEN if chat.active else FAINT)
        self.h_close.pack(side="right")
        self.h_stop.pack(side="right", padx=8)
        self.h_stop.configure(bg=PINK if chat.active else LINE, fg="white" if chat.active else FAINT)

    def show(self, chat):
        old, self.current = self.current, chat
        chat.unread = 0
        if old:
            old.paint()
        chat.paint()
        if self.view != "chats":
            self.switch("chats")
        self.header(chat)
        self.render(chat)

    def render(self, chat):
        self.canvas.delete("all")
        self.y = 18
        for ev in chat.events[-250:]:
            self.draw(ev, chat, scroll=False)
        self.canvas.configure(scrollregion=(0, 0, self.width, self.y + 20))
        self.canvas.yview_moveto(1.0)

    def draw(self, ev, chat, scroll=True):
        c = self.canvas
        kind, text, when = ev.get("kind"), ev.get("text", ""), ev.get("time", "")
        width = max(self.width, 400)
        wrap = int(min(560, width * 0.62))
        pad, r = 14, 16
        if kind in ("in", "out"):
            out = kind == "out"
            name = ""
            if not out:
                name = split_who(ev.get("who"))[0]
            elif chat.key == "*":
                name = "Talos → " + split_who(ev.get("who"))[0]
            meta = when + (f"  ·  {ev['secs']}" if ev.get("secs") else "")
            # medir
            t = c.create_text(0, 0, text=text, font=self.f_text, width=wrap, anchor="nw")
            x1, y1, x2, y2 = c.bbox(t)
            tw, th = x2 - x1, y2 - y1
            nw = self.f_bold.measure(name) if name else 0
            mw = self.f_tiny.measure(meta)
            bw = max(tw, nw, mw) + pad * 2
            bh = th + pad * 2 + (20 if name else 0) + 16
            bx = width - 28 - bw if out else 28
            by = self.y
            fill = OUT_BUBBLE if out else IN_BUBBLE
            bubble = rounded(c, bx, by, bx + bw, by + bh, r, fill=fill, outline="")
            if out:  # borde suave con el color del logo
                rounded(c, bx, by, bx + bw, by + bh, r, fill="", outline="#6a2a63", width=1)
            ty = by + pad
            if name:
                c.create_text(bx + pad, ty, text=name, font=self.f_bold, fill=ORANGE if out else
                              AVATARS[sum(map(ord, name)) % len(AVATARS)], anchor="nw")
                ty += 20
            c.coords(t, bx + pad, ty)
            c.itemconfigure(t, fill=TEXT)
            c.tag_raise(t)
            c.create_text(bx + bw - pad, by + bh - 8, text=meta, font=self.f_tiny, fill=MUTED if out else FAINT,
                          anchor="se")
            self.y = by + bh + 10
        elif kind == "note":
            t = c.create_text(width / 2, self.y + 12, text=text, font=self.f_text, fill="#ffd27a", width=wrap)
            x1, y1, x2, y2 = c.bbox(t)
            rounded(c, x1 - 14, y1 - 8, x2 + 14, y2 + 8, 14, fill=NOTE_BG, outline="")
            c.tag_raise(t)
            self.y = y2 + 18
        else:
            icon = {"start": "▶  ", "stop": "■  "}.get(kind, "")
            t = c.create_text(width / 2, self.y + 10, text=f"{icon}{text}   ·   {when}", font=self.f_small,
                              fill=FAINT, width=wrap)
            x1, y1, x2, y2 = c.bbox(t)
            rounded(c, x1 - 12, y1 - 5, x2 + 12, y2 + 5, 12, fill=SIDE, outline="")
            c.tag_raise(t)
            self.y = y2 + 16
        if scroll:
            c.configure(scrollregion=(0, 0, width, self.y + 20))
            c.yview_moveto(1.0)

    def stop_current(self):
        chat = self.current
        if chat and chat.key != "*" and chat.active:
            send(f"stop {chat.key}")
            self.h_status.configure(text="parando…", fg=MUTED)

    def remove_current(self):
        chat = self.current
        if not chat or chat.key == "*":
            return
        if chat.active:
            send(f"stop {chat.key}")
        chat.row.destroy()
        self.chats.pop(chat.key, None)
        self.show(self.all)
        self.counter()

    def chat(self, key, who):
        if key not in self.chats:
            self.chats[key] = Chat(self, key, who or key)
        return self.chats[key]

    def counter(self):
        active = sum(1 for c in self.chats.values() if c.active)
        self.count.configure(text=f"{active} chat activo" if active == 1 else f"{active} chats activos")

    def handle(self, ev):
        key, kind = ev.get("key"), ev.get("kind")
        if kind == "reset":
            for c in self.chats.values():
                c.set_active(False)
        elif kind == "stop":
            for k in ev.get("keys", []):
                if k in self.chats:
                    self.chats[k].set_active(False)
                    self.chats[k].add(ev)
            self.all.add(ev)
        elif key:
            chat = self.chat(key, ev.get("who"))
            if kind == "start" and not chat.active:
                chat.set_active(True)
            chat.row.pack_forget()
            chat.row.pack(fill="x", after=self.all.row)  # el mas reciente arriba
            chat.add(ev)
            if kind in ("in", "out", "note", "start"):
                self.all.add(ev)
        else:
            self.all.add(ev)
        self.counter()

    # ---------- consola ----------
    NOISE = re.compile(r"\[(whatsmeow|Whatsmeow)[^\]]*(WARNING|INFO)\]|\[httpx INFO\]|SessionCipher|"
                       r"^\[(WARNING|ERROR)\] \d{4}-")

    def console_line(self, line):
        self.con_lines.append(line)
        if len(self.con_lines) > 4000:
            self.con_lines = self.con_lines[-3000:]
        self.status_from(line)
        if self.only_talos.get() and self.NOISE.search(line):
            return
        self.write_console(line)

    def write_console(self, line):
        low = line.lower()
        tag = ("err" if ("error" in low or "traceback" in low or "falló" in low or "❌" in line) else
               "warn" if "warning" in low else
               "bot" if line.startswith("[Bot") else
               "heard" if line.startswith("Heard") else
               "ok" if any(w in low for w in ("lista", "conectado", "listo")) else
               "dim" if "httpx" in low else "")
        self.console.configure(state="normal")
        self.console.insert("end", line + "\n", tag)
        if int(self.console.index("end-1c").split(".")[0]) > 3500:
            self.console.delete("1.0", "500.0")
        self.console.configure(state="disabled")
        if self.view == "consola":
            self.console.see("end")

    def redraw_console(self):
        self.console.configure(state="normal")
        self.console.delete("1.0", "end")
        self.console.configure(state="disabled")
        for line in self.con_lines[-2500:]:
            if not (self.only_talos.get() and self.NOISE.search(line)):
                self.write_console(line)

    def status_from(self, line):
        low = line.lower()
        changed = True
        if low.startswith("ia lista"):
            self.status["ia"] = ("IA", "lista", GREEN)
        elif "no pude cargar la ia" in low:
            self.status["ia"] = ("IA", "error", RED)
        elif low.startswith("whatsapp directo:"):
            if "conectado" in low and "des" not in low:
                self.status["wa"] = ("WhatsApp", "conectado", GREEN)
            elif "qr" in low:
                self.status["wa"] = ("WhatsApp", "escanea el QR", ORANGE)
            else:
                self.status["wa"] = ("WhatsApp", "revisar", ORANGE)
        elif low.startswith("celular"):
            self.status["cel"] = ("Celular", "esperando" if "esperando" in low else
                                  "conectado" if "conectado" in low else "…", ORANGE if "esperando" in low else GREEN)
        else:
            changed = False
        if changed:
            self.paint_pills()

    # ---------- leer lo nuevo ----------
    def tail(self, path, offset):
        try:
            size = os.path.getsize(path)
        except OSError:
            return offset, []
        if size < offset:
            offset = 0
        if size == offset:
            return offset, []
        with open(path, "rb") as f:
            f.seek(offset)
            data = f.read()
        end = data.rfind(b"\n") + 1
        return offset + end, data[:end].decode("utf-8", "replace").splitlines()

    def poll(self):
        self.ev_offset, lines = self.tail(EVENTS, self.ev_offset)
        for line in lines:
            try:
                self.handle(json.loads(line))
            except Exception as e:
                print("evento:", e)
        self.con_offset, lines = self.tail(CONSOLE, self.con_offset)
        for line in lines:
            self.console_line(line.rstrip("\r"))
        if self.pid and not alive(self.pid) and os.path.exists(os.path.join(HERE, "whatsapp_revincular.txt")):
            self.console_line("— Reiniciando TALOS para pedirte el QR de WhatsApp —")
            self.pid = start_talos()  # se cerro para volver a vincular WhatsApp: se abre de nuevo
            self.owns = True
        elif self.pid and not alive(self.pid):
            self.pid = None
            self.status["ia"] = ("IA", "apagada", FAINT)
            self.status["wa"] = ("WhatsApp", "apagado", FAINT)
            self.paint_pills()
            self.console_line("— TALOS se cerró —")
        self.root.after(300, self.poll)

    # ---------- cerrar ----------
    def on_close(self, ask=True, quit_only=False):
        if not self.pid:
            self.root.destroy()
            return
        if quit_only:
            if messagebox.askyesno("Apagar TALOS", "¿Apagar TALOS por completo?", parent=self.root):
                stop_talos(self.pid)
                self.root.destroy()
            return
        answer = messagebox.askyesnocancel(
            "Cerrar TALOS", "¿Apagar TALOS también?\n\nSí: se apaga todo.\nNo: solo se cierra esta ventana y "
            "TALOS sigue trabajando (ábrela otra vez desde el acceso directo).", parent=self.root)
        if answer is None:
            return
        if answer:
            stop_talos(self.pid)
        self.root.destroy()


if __name__ == "__main__":
    App().root.mainloop()
