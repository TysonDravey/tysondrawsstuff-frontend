"""
Photo Tools for Tyson Draws Stuff: studio poster photos, their templates, and framed-painting corners.

    tools\\venv\\Scripts\\pythonw tools\\photo_tools\\photo_tools.py     (or the tray: Photo Tools)

Poster Mockups  pick a poster product (new ones show up once they have the painting photo and Has Poster),
                pick a template, check the preview, then Add to product (adds one more photo; only a photo
                from the same template is ever replaced) or Save to disk (for Etsy/Instagram).
Templates       New template: a photo of someone holding a blank white sheet, then drag four dots onto the
                sheet's corners. Existing templates are never changed by adding one.
Frame Corners   opens the corner picker (scripts/frames/corner_picker.py) for photos of framed paintings.

The engine is tools/etsy/poster_mockup.py; this window only drives it.
"""
from __future__ import annotations

import json
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
import traceback
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

import numpy as np
import requests
from PIL import Image, ImageDraw, ImageOps, ImageTk

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parent
FRONTEND = TOOLS.parent
sys.path.insert(0, str(TOOLS / "etsy"))
import poster_mockup as pm  # noqa: E402
import orders  # noqa: E402

FRAMES = FRONTEND / "scripts" / "frames"
CORNERS = FRAMES / "corners"
LOG = HERE / "photo_tools.log"
PYW = TOOLS / "venv" / "Scripts" / "pythonw.exe"
NO_WINDOW = 0x08000000
PREVIEW = (560, 600)
PHOTO_TYPES = [("Images", "*.jpg *.jpeg *.png *.webp *.heic *.tif *.tiff"), ("All files", "*.*")]


def log(msg: str) -> None:
    try:
        with LOG.open("a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg.rstrip() + "\n")
    except OSError:
        pass


def thumb(im: Image.Image, box: tuple[int, int]) -> ImageTk.PhotoImage:
    im = im.copy()
    im.thumbnail(box, Image.LANCZOS)
    return ImageTk.PhotoImage(im)


def open_image(path: str) -> Image.Image:
    """A painting image the right way up (phone EXIF rotation), RGB."""
    return ImageOps.exif_transpose(Image.open(path)).convert("RGB")


def sample_art(shape: str = "portrait") -> Image.Image:
    """A stand-in painting for template previews when no product is loaded."""
    w, h = (800, 1100) if shape == "portrait" else (1100, 800)
    y, x = np.mgrid[0:h, 0:w]
    a = np.stack([120 + 100 * np.sin(x / 90.0), 90 + 80 * np.cos(y / 70.0), 160 + 60 * np.sin((x + y) / 120.0)], -1)
    im = Image.fromarray(np.clip(a, 0, 255).astype(np.uint8))
    d = ImageDraw.Draw(im)
    d.rectangle((20, 20, w - 21, h - 21), outline=(255, 255, 255), width=8)
    d.text((w // 2 - 30, h // 2), "SAMPLE", fill=(255, 255, 255))
    return im


# =========================================================================== app shell

class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("TDS Admin")
        self.geometry("1180x800")
        self.minsize(980, 680)
        self._q: queue.Queue = queue.Queue()
        self.last_art: Image.Image | None = None   # the painting last loaded on the Poster tab (for template previews)
        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=6, pady=6)
        self.posters = PosterTab(nb, self)
        self.templates = TemplatesTab(nb, self)
        self.frames = FramesTab(nb, self)
        self.orders = OrdersTab(nb, self)
        nb.add(self.orders, text="  Orders  ")
        nb.add(self.posters, text="  Poster Mockups  ")
        nb.add(self.templates, text="  Templates  ")
        nb.add(self.frames, text="  Frame Corners  ")
        self.small = SmallPrintsTab(nb, self)
        nb.add(self.small, text="  8×10 Prints  ")
        def changed(_e):
            tab = self.nametowidget(nb.select())
            if tab is self.templates:
                self.templates.refresh()
            elif tab in (self.small, self.orders) and not tab.rows:
                tab.load()

        nb.bind("<<NotebookTabChanged>>", changed)
        self.after(300, self.orders.load)   # Orders is the first tab
        self.after(100, self._poll)
        self.posters.load_products()

    def report_callback_exception(self, exc, val, tb):  # pythonw has no console: show it
        log("".join(traceback.format_exception(exc, val, tb)))
        messagebox.showerror("Something went wrong", f"{val}\n\n(details in {LOG.name})")

    def run(self, fn, done=None, fail=None):
        """Run fn() on a worker thread; done(result) / fail(exc) then run on the Tk thread."""
        def work():
            try:
                self._q.put((done, fn()))
            except Exception as e:  # noqa: BLE001
                log(f"{fn}: " + traceback.format_exc())
                self._q.put((fail or self.show_error, e))
        threading.Thread(target=work, daemon=True).start()

    def call(self, fn, *args):
        """From a worker thread: run fn(*args) on the Tk thread."""
        self._q.put((lambda _r: fn(*args), None))

    def _poll(self):
        try:
            while True:
                cb, val = self._q.get_nowait()
                if cb:
                    try:
                        cb(val)
                    except Exception:  # noqa: BLE001
                        self.report_callback_exception(*sys.exc_info())
        except queue.Empty:
            pass
        self.after(80, self._poll)

    def show_error(self, e: Exception):
        messagebox.showerror("TDS Admin", str(e) or type(e).__name__)


# =========================================================================== Poster Mockups

class PosterTab(ttk.Frame):
    def __init__(self, master, app: App):
        super().__init__(master, padding=8)
        self.app = app
        self.products: list[dict] = []
        self.shown: list[dict] = []
        self.p: dict | None = None
        self.art: Image.Image | None = None
        self.art_source = ""
        self.result: Image.Image | None = None
        self.tpl_choices: list[pm.Template] = []
        self.busy = False

        left = ttk.Frame(self)
        left.pack(side="left", fill="y")
        self.only_missing = tk.BooleanVar(value=True)
        ttk.Checkbutton(left, text="Only ones without a studio photo", variable=self.only_missing,
                        command=self.fill_list).pack(anchor="w")
        self.all_paintings = tk.BooleanVar(value=False)
        ttk.Checkbutton(left, text="All paintings (not only ones with posters)", variable=self.all_paintings,
                        command=self.load_products).pack(anchor="w")
        self.search = tk.StringVar()
        self.search.trace_add("write", lambda *_: self.fill_list())
        row = ttk.Frame(left)
        row.pack(fill="x", pady=4)
        ttk.Label(row, text="Find").pack(side="left")
        ttk.Entry(row, textvariable=self.search).pack(side="left", fill="x", expand=True, padx=4)
        ttk.Button(row, text="↻", width=3, command=self.load_products).pack(side="left")
        lf = ttk.Frame(left)
        lf.pack(fill="both", expand=True)
        self.lb = tk.Listbox(lf, width=40, activestyle="none", exportselection=False)
        sb = ttk.Scrollbar(lf, command=self.lb.yview)
        self.lb.config(yscrollcommand=sb.set)
        self.lb.pack(side="left", fill="both", expand=True)
        sb.pack(side="left", fill="y")
        self.lb.bind("<<ListboxSelect>>", self.on_pick)
        ttk.Label(left, text="★ = has a studio photo   (draft) = not on the site yet", foreground="#666").pack(anchor="w")
        bf = ttk.LabelFrame(left, text="Batch", padding=6)
        bf.pack(fill="x", pady=(8, 0))
        self.rotate = tk.BooleanVar(value=True)
        ttk.Checkbutton(bf, text="Take turns through the templates", variable=self.rotate).pack(anchor="w")
        self.batch_btn = ttk.Button(bf, text="Add to every product without one…", command=self.batch)
        self.batch_btn.pack(fill="x", pady=(4, 0))

        right = ttk.Frame(self)
        right.pack(side="left", fill="both", expand=True, padx=(12, 0))
        self.title_lbl = ttk.Label(right, text="Pick a product on the left", font=("Segoe UI", 13, "bold"))
        self.title_lbl.pack(anchor="w")
        self.info = ttk.Label(right, text="", foreground="#555", wraplength=560, justify="left")
        self.info.pack(anchor="w", pady=(0, 6))
        ctl = ttk.Frame(right)
        ctl.pack(fill="x")
        ttk.Label(ctl, text="Template").pack(side="left")
        self.tpl = ttk.Combobox(ctl, state="readonly", width=38)
        self.tpl.pack(side="left", padx=6)
        self.tpl.bind("<<ComboboxSelected>>", lambda e: self.render())
        ttk.Button(ctl, text="Use a different painting image…", command=self.pick_art).pack(side="left", padx=6)
        self.src_lbl = ttk.Label(right, text="", foreground="#777")
        self.src_lbl.pack(anchor="w", pady=(2, 0))
        self.preview = ttk.Label(right, anchor="center")
        self.preview.pack(fill="both", expand=True, pady=6)
        act = ttk.Frame(right)
        act.pack(fill="x")
        self.replace_printful = tk.BooleanVar(value=False)
        ttk.Checkbutton(act, text="Also remove the old Printful poster photo", variable=self.replace_printful
                        ).pack(side="left")
        self.add_btn = ttk.Button(act, text="Add to product", command=self.add)
        self.add_btn.pack(side="right")
        ttk.Button(act, text="Save to disk…", command=self.save_disk).pack(side="right", padx=6)
        self.status = ttk.Label(right, text="", foreground="#335")
        self.status.pack(anchor="e", pady=(4, 0))

    def say(self, text: str):
        self.status.config(text=text)

    # ---- products
    def load_products(self):
        self.say("Loading products from Strapi…")
        everything = self.all_paintings.get()   # Tk values: read here

        def fetch():
            last = None
            for attempt in range(25):   # Strapi sleeps on Railway; the first request wakes it (can take ~2 min)
                try:
                    return pm.poster_products(everything)
                except requests.HTTPError as e:
                    code = e.response.status_code if e.response is not None else 0
                    if code in (401, 403):
                        raise RuntimeError("Strapi refused the token (STRAPI_WRITE_TOKEN in .env.railway).") from e
                    if 400 <= code < 500:   # a bad request won't get better by waiting
                        raise RuntimeError(f"Strapi said no ({code}): {e.response.text[:200]}") from e
                    last = e
                except (requests.RequestException, ValueError) as e:
                    last = e
                self.app.call(self.say, f"Waking Strapi… ({attempt + 1})")
                time.sleep(10)
            raise RuntimeError(f"Couldn't reach Strapi: {last}")

        def done(rows):
            self.products = rows
            self.fill_list()
            self.say(f"{len(rows)} {'paintings' if everything else 'poster products'}")

        self.app.run(fetch, done, lambda e: (self.say("Couldn't load products"), self.app.show_error(e)))

    def fill_list(self):
        q = self.search.get().strip().lower()
        self.shown = [p for p in self.products
                      if (not self.only_missing.get() or not pm.studio_photos(p))
                      and (not q or q in (p.get("title") or "").lower() or q in p["slug"])]
        self.lb.delete(0, "end")
        for p in self.shown:
            mark = "★ " if pm.studio_photos(p) else "   "
            draft = "" if p.get("live") else "  (draft)"
            self.lb.insert("end", f"{mark}{(p.get('title') or p['slug']).replace(' - Original Art', '')}{draft}")
        if self.p in self.shown:
            i = self.shown.index(self.p)
            self.lb.selection_set(i)
            self.lb.see(i)

    def on_pick(self, _e=None):
        sel = self.lb.curselection()
        if not sel:
            return
        p = self.shown[sel[0]]
        if p is self.p:
            return
        self.p, self.art, self.result = p, None, None
        self.size = pm.painting_size(p)
        self.title_lbl.config(text=(p.get("title") or p["slug"]).replace(" - Original Art", ""))
        self.describe_product()
        self.preview.config(image="", text="Loading the painting…")
        if not p["images"]:
            self.preview.config(text="This product has no photos in Strapi yet.\nAdd the painting photo first.")
            return

        def got(im, p=p):
            if p is not self.p:
                return
            self.set_art(im, "the product's first photo in Strapi")

        self.app.run(lambda: pm.fetch(p["images"][0]["url"]).convert("RGB"), got)

    def describe_product(self):
        p = self.p
        have = pm.studio_photos(p)
        names = [("original studio" if n == "legacy" else n) for n in have]
        size = pm.painting_size(p)
        self.info.config(text=(f"{size[0]:g} × {size[1]:g}″.  " if size else "Size not in the description (rooms "
                               "assume 16 × 20″).  ") + f"{len(p['images'])} photo(s) in Strapi."
                         + (f"  Studio/room photos from: {', '.join(names)}." if names else "  No studio photo yet."))

    def set_art(self, im: Image.Image, source: str):
        self.art, self.art_source = im, source
        self.app.last_art = im
        fits = pm.fitting(im)
        others = [t for t in pm.templates() if t not in fits]
        self.tpl_choices = fits + others
        labels = [f"{t.label}  [{t.name}]" for t in fits] + [f"{t.label}  [{t.name}]  (other shape)" for t in others]
        self.tpl.config(values=labels)
        have = set(pm.studio_photos(self.p)) if self.p else set()
        # default: the first fitting template this product doesn't have a photo from yet
        pick = next((i for i, t in enumerate(fits) if t.name not in have and not (t.legacy and "legacy" in have)), 0)
        self.tpl.current(pick)
        self.src_lbl.config(text=f"Painting: {source} ({im.width}×{im.height})")
        self.render()

    def pick_art(self):
        if not self.p:
            messagebox.showinfo("TDS Admin", "Pick a product first.")
            return
        f = filedialog.askopenfilename(title="Painting image", filetypes=PHOTO_TYPES)
        if f:
            self.set_art(open_image(f), Path(f).name)

    def template(self) -> pm.Template | None:
        i = self.tpl.current()
        return self.tpl_choices[i] if 0 <= i < len(self.tpl_choices) else None

    def render(self):
        t, art = self.template(), self.art
        if not (t and art):
            return
        self.result = None
        self.preview.config(text="Making the preview…")

        def done(im, t=t, art=art):
            if art is not self.art or t is not self.template():
                return
            self.result = im
            self._tk = thumb(im, PREVIEW)
            self.preview.config(image=self._tk, text="")

        def fail(e, t=t, art=art):
            if art is self.art and t is self.template():
                self.preview.config(image="", text=str(e))
                self._tk = None

        size = getattr(self, "size", None)
        self.app.run(lambda: pm.make(art, t, size), done, fail)

    # ---- actions
    def save_disk(self):
        if not self.result:
            return
        t = self.template()
        f = filedialog.asksaveasfilename(title="Save studio photo", defaultextension=".jpg",
                                         initialdir=str(pm.OUT) if pm.OUT.exists() else None,
                                         initialfile=pm.upload_name(self.p["slug"], t),
                                         filetypes=[("JPEG", "*.jpg")])
        if f:
            self.result.convert("RGB").save(f, "JPEG", quality=90)
            self.say(f"Saved {Path(f).name}")

    def add(self):
        if not (self.p and self.result) or self.busy:
            return
        p, t, im = self.p, self.template(), self.result
        same = [i["name"] for i in p["images"][1:] if pm.made_by(i["name"], t)]
        msg = f"Add this photo to “{self.title_lbl.cget('text')}” in Strapi?"
        if same:
            msg += f"\n\nIt replaces the photo already made with this template:\n{', '.join(same)}"
        if self.replace_printful.get():
            msg += "\n\nThe old Printful poster photo is removed from the product too."
        if not p.get("live"):
            msg += "\n\n(The product is a draft; it stays a draft.)"
        if not messagebox.askyesno("Add to product", msg):
            return
        self.busy = True
        self.add_btn.config(state="disabled")
        self.say("Uploading…")

        def done(text):
            self.busy = False
            self.add_btn.config(state="normal")
            self.say(text + ". The site shows it after the next Deploy Preview / Publish Live.")
            self.describe_product()
            self.fill_list()

        def fail(e):
            self.busy = False
            self.add_btn.config(state="normal")
            self.say("Upload failed")
            self.app.show_error(e)

        printful = self.replace_printful.get()   # Tk variables can only be read on this thread
        self.app.run(lambda: pm.add_studio_photo(p, t, image=im, replace_printful=printful), done, fail)

    def batch(self):
        if self.busy:
            return
        todo = [p for p in self.products if p["images"] and not pm.studio_photos(p)]
        if not todo:
            messagebox.showinfo("Batch", "Every poster product already has a studio photo.")
            return
        how = "taking turns through the templates that fit" if self.rotate.get() else "with the default template"
        if not messagebox.askyesno("Batch", f"Add a studio photo to {len(todo)} product(s), {how}?\n\n"
                                            + "\n".join((p.get('title') or p['slug']) for p in todo[:15])
                                            + ("\n…" if len(todo) > 15 else "")):
            return
        self.busy = True
        self.batch_btn.config(state="disabled")
        rotate, printful = self.rotate.get(), self.replace_printful.get()

        def work():
            turn, done = {}, []
            for n, p in enumerate(todo, 1):
                self.app.call(self.say, f"[{n}/{len(todo)}] {p['slug']}…")
                art = pm.fetch(p["images"][0]["url"]).convert("RGB")
                fits = [t for t in pm.fitting(art) if not pm.is_small(t)] or pm.fitting(art)   # posters, not 8×10s
                shape = pm.shape_of(art.width, art.height)
                k = turn.get(shape, 0)
                t = fits[k % len(fits)] if rotate else fits[0]
                turn[shape] = k + 1
                try:
                    done.append(pm.add_studio_photo(p, t, art, printful))
                except pm.TooBig as e:
                    done.append(f"{p['slug']}: skipped, {e}")
            return done

        def finish(lines):
            self.busy = False
            self.batch_btn.config(state="normal")
            self.fill_list()
            self.say(f"Added {len(lines)} studio photo(s)")
            messagebox.showinfo("Batch done", "\n".join(lines[:30]))

        def fail(e):
            self.busy = False
            self.batch_btn.config(state="normal")
            self.fill_list()
            self.app.show_error(e)

        self.app.run(work, finish, fail)


# =========================================================================== Templates

class TemplatesTab(ttk.Frame):
    def __init__(self, master, app: App):
        super().__init__(master, padding=8)
        self.app = app
        self.items: list[pm.Template] = []
        left = ttk.Frame(self)
        left.pack(side="left", fill="y")
        self.lb = tk.Listbox(left, width=44, activestyle="none", exportselection=False)
        self.lb.pack(fill="both", expand=True)
        self.lb.bind("<<ListboxSelect>>", lambda e: self.show())
        ttk.Button(left, text="New template…", command=self.new).pack(fill="x", pady=(8, 2))
        ttk.Button(left, text="New room template (true size)…", command=self.new_room).pack(fill="x", pady=2)
        self.edit_btn = ttk.Button(left, text="Move corners…", command=self.edit)
        self.edit_btn.pack(fill="x", pady=2)
        ttk.Button(left, text="Rename…", command=self.rename).pack(fill="x", pady=2)
        self.del_btn = ttk.Button(left, text="Delete", command=self.delete)
        self.del_btn.pack(fill="x", pady=2)
        ttk.Label(left, text="Tips for a good template photo:\n• a plain white sheet, held flat\n"
                             "  (taped to card helps)\n• soft, even light, no glare on it\n"
                             "• fingers on the edges only\n• the whole sheet in the photo\n"
                             "\nThe two original studio templates\nare protected (51 products use them).",
                  foreground="#555", justify="left").pack(anchor="w", pady=(12, 0))
        right = ttk.Frame(self)
        right.pack(side="left", fill="both", expand=True, padx=(12, 0))
        self.head = ttk.Label(right, text="", font=("Segoe UI", 13, "bold"))
        self.head.pack(anchor="w")
        row = ttk.Frame(right)
        row.pack(fill="both", expand=True, pady=6)
        self.blank = ttk.Label(row)
        self.blank.pack(side="left", padx=(0, 10))
        self.sample = ttk.Label(row)
        self.sample.pack(side="left")
        ttk.Label(right, text="Left: the template photo and its sheet. Right: a sample painting on it "
                              "(the painting last opened on the Poster tab, if any).", foreground="#777"
                  ).pack(anchor="w")

    def refresh(self, select: str | None = None):
        cur = select or (self.items[self.lb.curselection()[0]].name if self.lb.curselection() else None)
        self.items = pm.templates()
        self.lb.delete(0, "end")
        for t in self.items:
            self.lb.insert("end", f"{t.label}   ·  {t.orientation}  ·  {t.name}")
        names = [t.name for t in self.items]
        i = names.index(cur) if cur in names else 0
        if self.items:
            self.lb.selection_clear(0, "end")
            self.lb.selection_set(i)
            self.lb.see(i)
            self.show()

    def current(self) -> pm.Template | None:
        sel = self.lb.curselection()
        return self.items[sel[0]] if sel else None

    def show(self):
        t = self.current()
        if not t:
            return
        self.head.config(text=t.label)
        for b in (self.edit_btn, self.del_btn):
            b.config(state="disabled" if t.legacy else "normal")
        photo = Image.open(t.dir / "photo.png").convert("RGB")
        d = ImageDraw.Draw(photo)
        lw = max(2, photo.width // 300)
        d.polygon([tuple(p) for p in t.corners], outline=(0, 255, 136), width=lw)
        if t.kind == pm.ROOM:
            m = pm.room_meta(t)
            d.line([tuple(m["measure"]["p1"]), tuple(m["measure"]["p2"])], fill=(63, 169, 255), width=lw)
            hx, hy = m["hang"]
            d.line([(hx - 40, hy), (hx + 40, hy)], fill=(255, 160, 32), width=lw)
            fr = pm.room_frame(m)
            self.head.config(text=f"{t.label}   (free wall {fr['W']:.0f} × {fr['H']:.0f}″)")
        self._blank = thumb(photo, (420, 560))
        self.blank.config(image=self._blank)
        self.sample.config(image="", text="…")
        art = self.app.last_art if self.app.last_art is not None else sample_art(t.orientation)

        def done(im, t=t):
            if t is self.current():
                self._sample = thumb(im, (420, 560))
                self.sample.config(image=self._sample, text="")

        def fail(e, t=t):
            if t is self.current():
                self.sample.config(image="", text=str(e))

        self.app.run(lambda: pm.make(art, t), done, fail)

    def new_room(self):
        f = filedialog.askopenfilename(title="Room photo with an empty wall", filetypes=PHOTO_TYPES)
        if not f:
            return
        photo = pm.load_photo(f)
        RoomEditor(self, self.app, photo, None, Path(f).stem.replace("_", " "),
                   on_save=lambda label, meta: self._save_room(label, photo, meta, Path(f).name))

    def _save_room(self, label: str, photo: Image.Image, meta: dict, source: str, name: str | None = None):
        if not name:
            base = pm.slugify(label)
            name, n = base, 2
            while (pm.TEMPLATES / name).exists():
                name, n = f"{base}-{n}", n + 1
        pm.save_room_template(name, label, photo, meta, source)
        self.refresh(select=name)

    def new(self):
        f = filedialog.askopenfilename(title="Template photo: someone holding a blank sheet, or a room with a "
                                             "picture on the wall", filetypes=PHOTO_TYPES)
        if not f:
            return
        photo = pm.load_photo(f)
        CornerEditor(self, self.app, photo, pm.suggest_corners(photo), Path(f).stem.replace("_", " "),
                     on_save=lambda label, corners, opts: self._save_new(label, photo, corners, Path(f).name, opts))

    def _save_new(self, label: str, photo: Image.Image, corners: list, source: str, opts: dict):
        base = pm.slugify(label)
        name, n = base, 2
        while (pm.TEMPLATES / name).exists():
            name, n = f"{base}-{n}", n + 1
        pm.save_template(name, label, photo, corners, source, **opts)
        self.refresh(select=name)

    def edit(self):
        t = self.current()
        if not t or t.legacy:
            return
        photo = Image.open(t.dir / "photo.png").convert("RGB")
        if t.kind == pm.ROOM:
            m = pm.room_meta(t)
            RoomEditor(self, self.app, photo, m, t.label,
                       on_save=lambda label, meta: self._save_room(label, photo, meta, m.get("source", ""), t.name))
            return
        settings = pm.template_settings(t)
        src = settings.pop("source")
        CornerEditor(self, self.app, photo, t.corners, t.label, settings=settings,
                     on_save=lambda label, corners, opts: (pm.save_template(t.name, label, photo, corners, src, **opts),
                                                           self.refresh(select=t.name)))

    def rename(self):
        t = self.current()
        if not t:
            return
        label = simpledialog.askstring("Rename", "Label shown in the template list:", initialvalue=t.label, parent=self)
        if label and label.strip():
            f = t.dir / "template.json"
            meta = json.loads(f.read_text(encoding="utf-8"))
            meta["label"] = label.strip()
            f.write_text(json.dumps(meta, indent=2), encoding="utf-8")
            self.refresh(select=t.name)

    def delete(self):
        t = self.current()
        if not t or t.legacy:
            return
        if messagebox.askyesno("Delete template", f"Delete the template “{t.label}”?\n\nStudio photos already "
                                                  "added to products stay as they are."):
            pm.delete_template(t.name)
            self.refresh()


class CornerEditor(tk.Toplevel):
    """Drag four dots onto the corners of the sheet (or of the picture on the wall); the right side previews
    a painting there."""
    VIEW = (760, 700)
    LOUPE, ZOOM = 170, 4

    def __init__(self, master, app: App, photo: Image.Image, corners: list, label: str, on_save,
                 settings: dict | None = None):
        super().__init__(master)
        self.app, self.photo, self.on_save = app, photo, on_save
        self.title("Template: put the dots on the corners")
        if settings is None:   # new photo: a white sheet found = held sheet, otherwise a wall picture
            settings = {"kind": pm.SHEET if pm.find_sheet_corners(photo) else pm.WALL, **pm.WALL_DEFAULTS,
                        "recolor_sides": True}
        self.kind = tk.StringVar(value=settings["kind"])
        self.brightness = tk.DoubleVar(value=settings["brightness"])
        self.light = tk.DoubleVar(value=settings["light"])
        self.recolor = tk.BooleanVar(value=settings.get("recolor_sides", True))
        self._job = None
        self.pts = [tuple(map(float, p)) for p in corners]
        self.sel, self.drag, self.gen = 0, False, 0
        self.art = app.last_art

        top = ttk.Frame(self, padding=6)
        top.pack(fill="x")
        ttk.Label(top, text="Name").pack(side="left")
        self.label = tk.StringVar(value=label)
        ttk.Entry(top, textvariable=self.label, width=32).pack(side="left", padx=6)
        ttk.Button(top, text="Save template", command=self.save).pack(side="right")
        ttk.Button(top, text="Cancel", command=self.destroy).pack(side="right", padx=6)
        ttk.Button(top, text="Find the sheet again", command=self.auto).pack(side="right", padx=6)
        self.howto = ttk.Label(self, text="", foreground="#555")
        self.howto.pack(anchor="w", padx=8)
        body = ttk.Frame(self)
        body.pack(fill="both", expand=True)
        self.s = min(self.VIEW[0] / photo.width, self.VIEW[1] / photo.height)
        self.small = ImageTk.PhotoImage(photo.resize((round(photo.width * self.s), round(photo.height * self.s))))
        self.cv = tk.Canvas(body, width=self.small.width(), height=self.small.height(), bg="#222",
                            highlightthickness=0)
        self.cv.pack(side="left", padx=6, pady=6)
        right = ttk.Frame(body)
        right.pack(side="left", fill="both", padx=6, pady=6)
        ttk.Label(right, text="Magnifier").pack(anchor="w")
        self.loupe = tk.Canvas(right, width=self.LOUPE, height=self.LOUPE, bg="#111", highlightthickness=0)
        self.loupe.pack(anchor="w")
        kf = ttk.LabelFrame(right, text="What's in the photo", padding=6)
        kf.pack(fill="x", pady=(10, 0))
        ttk.Radiobutton(kf, text="Someone holding a blank sheet (fingers stay on top)", value=pm.SHEET,
                        variable=self.kind, command=self.kind_changed).pack(anchor="w")
        ttk.Radiobutton(kf, text="A picture or frame on a wall (the whole area is replaced)", value=pm.WALL,
                        variable=self.kind, command=self.kind_changed).pack(anchor="w")
        self.wallbox = ttk.Frame(kf)
        for text, var, lo, hi in (("Brightness", self.brightness, 0.6, 1.2), ("Room light", self.light, 0.0, 1.0)):
            row = ttk.Frame(self.wallbox)
            row.pack(fill="x", pady=1)
            ttk.Label(row, text=text, width=11).pack(side="left")
            ttk.Scale(row, from_=lo, to=hi, variable=var, command=lambda _v: self.preview_soon()
                      ).pack(side="left", fill="x", expand=True)
        ttk.Checkbutton(self.wallbox, text="Recolour the old picture's canvas edges", variable=self.recolor,
                        command=self.preview).pack(anchor="w")
        ttk.Label(right, text="Preview").pack(anchor="w", pady=(8, 0))
        self.prev = ttk.Label(right, text="…")
        self.prev.pack(anchor="w")
        self.hint = ttk.Label(right, text="", foreground="#a33", wraplength=380, justify="left")
        self.hint.pack(anchor="w")
        row = ttk.Frame(right)
        row.pack(anchor="w", pady=4)
        ttk.Button(row, text="Try a different painting…", command=self.pick_art).pack(side="left")

        self.cv.bind("<ButtonPress-1>", self.press)
        self.cv.bind("<B1-Motion>", self.move)
        self.cv.bind("<ButtonRelease-1>", self.release)
        self.bind("<Tab>", lambda e: (self.select((self.sel + 1) % 4), "break")[1])
        for key, dx, dy in (("Left", -1, 0), ("Right", 1, 0), ("Up", 0, -1), ("Down", 0, 1)):
            self.bind(f"<{key}>", lambda e, dx=dx, dy=dy: self.nudge(dx, dy, 1))
            self.bind(f"<Shift-{key}>", lambda e, dx=dx, dy=dy: self.nudge(dx, dy, 10))
        self.select(0)
        self.kind_changed()
        self.transient(master.winfo_toplevel())
        self.grab_set()
        self.focus_set()

    def order(self):
        """Keep the dots as TL, TR, BR, BL whatever order they were dragged into."""
        c = np.array(self.pts)
        mid = c.mean(0)
        ang = np.arctan2(c[:, 1] - mid[1], c[:, 0] - mid[0])
        ring = [tuple(c[i]) for i in np.argsort(ang)]        # clockwise on screen, starting near the left
        start = int(np.argmin([x + y for x, y in ring]))      # top-left = smallest x+y
        return ring[start:] + ring[:start]

    # ---- drawing
    def select(self, k):
        self.sel = k
        self.redraw()
        self.draw_loupe()

    def redraw(self):
        cv, s = self.cv, self.s
        cv.delete("all")
        cv.create_image(0, 0, image=self.small, anchor="nw")
        p = [(x * s, y * s) for x, y in self.pts]
        cv.create_polygon(*sum(p, ()), outline="#00ff88", fill="", width=1)
        for k, (x, y) in enumerate(p):
            r = 7 if k == self.sel else 5
            cv.create_oval(x - r, y - r, x + r, y + r, outline="#ff3b6b" if k == self.sel else "#00ff88", width=2)

    def draw_loupe(self):
        x, y = self.pts[self.sel]
        half = self.LOUPE / self.ZOOM / 2 / self.s  # photo pixels around the dot
        box = (int(x - half), int(y - half), int(x + half), int(y + half))
        crop = self.photo.crop(box).resize((self.LOUPE, self.LOUPE), Image.NEAREST)
        self._loupe = ImageTk.PhotoImage(crop)
        self.loupe.delete("all")
        self.loupe.create_image(0, 0, image=self._loupe, anchor="nw")
        c = self.LOUPE / 2
        self.loupe.create_line(c, 0, c, self.LOUPE, fill="#ff3b6b")
        self.loupe.create_line(0, c, self.LOUPE, c, fill="#ff3b6b")

    def kind_changed(self):
        wall = self.kind.get() == pm.WALL
        if wall:
            self.wallbox.pack(fill="x", pady=(4, 0))
        else:
            self.wallbox.pack_forget()
        self.howto.config(text=("Drag each dot onto a corner of the picture's front (inside its frame, if it has one)."
                                if wall else "Drag each dot onto a corner of the sheet (the paper's edge, not the fingers).")
                          + "  Tab: next dot · arrows: nudge (Shift ×10)")
        self.preview()

    def options(self) -> dict:
        return {"kind": self.kind.get(), "brightness": round(self.brightness.get(), 3),
                "light": round(self.light.get(), 3), "recolor_sides": self.recolor.get()}

    def preview_soon(self):
        if self._job:
            self.after_cancel(self._job)
        self._job = self.after(250, self.preview)

    def preview(self):
        self.gen += 1
        gen, pts, photo, o = self.gen, self.order(), self.photo, self.options()   # Tk values: read here
        w, h = pm.quad_size(pts)
        art = self.art if self.art is not None else sample_art(pm.shape_of(w, h))

        def work():
            mask, shade = pm.analyse(photo, pts, o["kind"], o["brightness"], o["light"])
            wall = o["kind"] == pm.WALL
            sides = pm.canvas_sides(photo, pts) if wall and o["recolor_sides"] else None
            paper = None if wall else pm.paper_share(photo, pts)
            return pm.render(art, photo, mask, shade, pts, sides=sides), paper

        def done(res):
            im, paper = res
            if gen == self.gen and self.winfo_exists():
                self._prev = thumb(im, (380, 520))
                self.prev.config(image=self._prev, text="")
                self.hint.config(text="This area isn't a blank sheet, so nothing shows. For a picture hanging on a "
                                      "wall, choose \u201cA picture or frame on a wall\u201d above."
                                 if paper is not None and paper < 0.3 else "")

        self.app.run(work, done)

    # ---- editing
    def press(self, e):
        p = [(x * self.s, y * self.s) for x, y in self.pts]
        k = min(range(4), key=lambda k: (p[k][0] - e.x) ** 2 + (p[k][1] - e.y) ** 2)
        self.drag = True
        self.select(k)
        self.move(e)

    def move(self, e):
        if not self.drag:
            return
        x = min(max(e.x / self.s, 0), self.photo.width - 1)
        y = min(max(e.y / self.s, 0), self.photo.height - 1)
        self.pts[self.sel] = (x, y)
        self.redraw()
        self.draw_loupe()

    def release(self, _e):
        self.drag = False
        self.preview()

    def nudge(self, dx, dy, n):
        x, y = self.pts[self.sel]
        self.pts[self.sel] = (min(max(x + dx * n / self.s, 0), self.photo.width - 1),
                              min(max(y + dy * n / self.s, 0), self.photo.height - 1))
        self.redraw()
        self.draw_loupe()
        if self._nudge_job:
            self.after_cancel(self._nudge_job)
        self._nudge_job = self.after(300, self.preview)

    _nudge_job = None

    def auto(self):
        self.pts = [tuple(map(float, p)) for p in pm.suggest_corners(self.photo)]
        self.select(0)
        self.preview()

    def pick_art(self):
        f = filedialog.askopenfilename(title="Painting to preview with", filetypes=PHOTO_TYPES, parent=self)
        if f:
            self.art = open_image(f)
            self.preview()

    def save(self):
        label = self.label.get().strip()
        if not label:
            messagebox.showinfo("Template", "Give it a name first.", parent=self)
            return
        w, h = pm.quad_size(self.order())
        if w < 40 or h < 40:
            messagebox.showinfo("Template", "The sheet is too small; drag the dots onto its corners.", parent=self)
            return
        self.on_save(label, self.order(), self.options())
        self.destroy()


class RoomEditor(tk.Toplevel):
    """A room with an empty wall, for true-size photos. Green dots: the free wall area (a real rectangle on
    the wall). Blue line: something flush with the wall whose size you know (a door). Orange dot: where the
    bottom centre of a painting sits (a little above the furniture). The preview hangs a painting at its real
    size."""
    VIEW = (820, 620)
    LOUPE, ZOOM = 170, 4
    COLORS = ["#00ff88"] * 4 + ["#3fa9ff"] * 2 + ["#ffa020"]
    TEST_SIZES = ["The painting's own size", "8 × 10", "12 × 16", "16 × 20", "24 × 36", "30 × 40"]
    PRESETS = ["80  (door height)", "32  (door width)", "36  (wide door)", "4.5  (light switch plate)"]

    def __init__(self, master, app: App, photo: Image.Image, meta: dict | None, label: str, on_save,
                 art_size: tuple[float, float] | None = None):
        super().__init__(master)
        self.app, self.photo, self.on_save, self.art_size = app, photo, on_save, art_size
        self.title("Room template: free wall, a measurement, and where paintings hang")
        W, H = photo.size
        meta = meta or {"corners": [[W * .22, H * .05], [W * .75, H * .05], [W * .75, H * .6], [W * .22, H * .6]],
                        "measure": {"p1": [W * .88, H * .15], "p2": [W * .88, H * .87], "inches": 80},
                        "hang": [W * .48, H * .58], "light": pm.ROOM_DEFAULTS["light"], "brightness": None}
        self.pts = [tuple(map(float, p)) for p in meta["corners"]] + \
            [tuple(map(float, meta["measure"]["p1"])), tuple(map(float, meta["measure"]["p2"])),
             tuple(map(float, meta["hang"]))]
        self.inches = tk.StringVar(value=f"{float(meta['measure']['inches']):g}")
        self.light = tk.DoubleVar(value=float(meta.get("light", pm.ROOM_DEFAULTS["light"])))
        self.auto_bright = tk.BooleanVar(value=not meta.get("brightness"))
        self.brightness = tk.DoubleVar(value=float(meta.get("brightness") or 0.8))
        self.test = tk.StringVar(value=self.TEST_SIZES[0] if art_size else "16 × 20")
        self.sel, self.drag, self.gen, self._job = 0, False, 0, None
        self.art = app.last_art

        top = ttk.Frame(self, padding=6)
        top.pack(fill="x")
        ttk.Label(top, text="Name").pack(side="left")
        self.label = tk.StringVar(value=label)
        ttk.Entry(top, textvariable=self.label, width=32).pack(side="left", padx=6)
        ttk.Button(top, text="Save template", command=self.save).pack(side="right")
        ttk.Button(top, text="Cancel", command=self.destroy).pack(side="right", padx=6)
        ttk.Label(self, text="Green: corners of the free wall area (where art may go).   Blue: a line along something "
                             "flush with the wall whose size you know.   Orange: where a painting's bottom edge "
                             "sits.   Tab: next dot · arrows: nudge (Shift ×10)", foreground="#555",
                  wraplength=1150, justify="left").pack(anchor="w", padx=8)
        body = ttk.Frame(self)
        body.pack(fill="both", expand=True)
        self.s = min(self.VIEW[0] / W, self.VIEW[1] / H)
        self.small = ImageTk.PhotoImage(photo.resize((round(W * self.s), round(H * self.s))))
        self.cv = tk.Canvas(body, width=self.small.width(), height=self.small.height(), bg="#222", highlightthickness=0)
        self.cv.pack(side="left", padx=6, pady=6, anchor="n")
        right = ttk.Frame(body)
        right.pack(side="left", fill="both", padx=6, pady=6)
        ttk.Label(right, text="Magnifier").pack(anchor="w")
        self.loupe = tk.Canvas(right, width=self.LOUPE, height=self.LOUPE, bg="#111", highlightthickness=0)
        self.loupe.pack(anchor="w")
        mf = ttk.LabelFrame(right, text="Measurement (blue line)", padding=6)
        mf.pack(fill="x", pady=(8, 0))
        row = ttk.Frame(mf)
        row.pack(fill="x")
        cb = ttk.Combobox(row, textvariable=self.inches, values=self.PRESETS, width=24)
        cb.pack(side="left")
        cb.bind("<<ComboboxSelected>>", lambda e: (self.inches.set(self.inches.get().split()[0]), self.preview()))
        cb.bind("<KeyRelease>", lambda e: self.preview_soon())
        ttk.Label(row, text="inches").pack(side="left", padx=4)
        self.scale_lbl = ttk.Label(mf, text="", foreground="#335")
        self.scale_lbl.pack(anchor="w", pady=(4, 0))
        lf = ttk.LabelFrame(right, text="Light", padding=6)
        lf.pack(fill="x", pady=(8, 0))
        row = ttk.Frame(lf)
        row.pack(fill="x")
        ttk.Label(row, text="Room light", width=11).pack(side="left")
        ttk.Scale(row, from_=0, to=1, variable=self.light, command=lambda _v: self.preview_soon()
                  ).pack(side="left", fill="x", expand=True)
        row = ttk.Frame(lf)
        row.pack(fill="x")
        ttk.Checkbutton(row, text="Auto brightness", variable=self.auto_bright, command=self.preview).pack(side="left")
        ttk.Scale(row, from_=0.5, to=1.15, variable=self.brightness,
                  command=lambda _v: (self.auto_bright.set(False), self.preview_soon())).pack(side="left", fill="x",
                                                                                              expand=True)
        row = ttk.Frame(right)
        row.pack(fill="x", pady=(8, 0))
        ttk.Label(row, text="Preview size").pack(side="left")
        ts = ttk.Combobox(row, textvariable=self.test, values=self.TEST_SIZES if art_size else self.TEST_SIZES[1:],
                          state="readonly", width=22)
        ts.pack(side="left", padx=6)
        ts.bind("<<ComboboxSelected>>", lambda e: self.preview())
        ttk.Button(row, text="Painting…", command=self.pick_art).pack(side="left")
        self.prev = ttk.Label(right, text="…")
        self.prev.pack(anchor="w", pady=(6, 0))
        self.hint = ttk.Label(right, text="", foreground="#a33", wraplength=420, justify="left")
        self.hint.pack(anchor="w")

        self.cv.bind("<ButtonPress-1>", self.press)
        self.cv.bind("<B1-Motion>", self.move)
        self.cv.bind("<ButtonRelease-1>", self.release)
        self.bind("<Tab>", lambda e: (self.select((self.sel + 1) % len(self.pts)), "break")[1])
        for key, dx, dy in (("Left", -1, 0), ("Right", 1, 0), ("Up", 0, -1), ("Down", 0, 1)):
            self.bind(f"<{key}>", lambda e, dx=dx, dy=dy: self.nudge(dx, dy, 1))
            self.bind(f"<Shift-{key}>", lambda e, dx=dx, dy=dy: self.nudge(dx, dy, 10))
        self.select(0)
        self.preview()
        self.transient(master.winfo_toplevel())
        self.grab_set()
        self.focus_set()

    # ---- the template as it stands
    def corners(self):
        c = np.array(self.pts[:4])
        mid = c.mean(0)
        ring = [tuple(c[i]) for i in np.argsort(np.arctan2(c[:, 1] - mid[1], c[:, 0] - mid[0]))]
        start = int(np.argmin([x + y for x, y in ring]))
        return ring[start:] + ring[:start]

    def meta(self) -> dict:
        try:
            inches = float(self.inches.get().split()[0])
        except (ValueError, IndexError):
            inches = 0.0
        return {"corners": [list(p) for p in self.corners()],
                "measure": {"p1": list(self.pts[4]), "p2": list(self.pts[5]), "inches": inches},
                "hang": list(self.pts[6]), "light": round(self.light.get(), 3),
                "brightness": None if self.auto_bright.get() else round(self.brightness.get(), 3)}

    def test_size(self):
        v = self.test.get()
        if v == self.TEST_SIZES[0]:
            return self.art_size
        a, b = (float(x) for x in v.replace("×", "x").split("x"))
        return a, b

    # ---- drawing
    def select(self, k):
        self.sel = k
        self.redraw()
        self.draw_loupe()

    def redraw(self):
        cv, s = self.cv, self.s
        cv.delete("all")
        cv.create_image(0, 0, image=self.small, anchor="nw")
        q = [(x * s, y * s) for x, y in self.pts[:4]]
        cv.create_polygon(*sum(q, ()), outline="#00ff88", fill="", width=1)
        (x1, y1), (x2, y2) = [(x * s, y * s) for x, y in self.pts[4:6]]
        cv.create_line(x1, y1, x2, y2, fill="#3fa9ff", width=2)
        hx, hy = self.pts[6][0] * s, self.pts[6][1] * s
        cv.create_line(hx - 30, hy, hx + 30, hy, fill="#ffa020", width=2)
        for k, (x, y) in enumerate(self.pts):
            r = 7 if k == self.sel else 5
            cv.create_oval(x * s - r, y * s - r, x * s + r, y * s + r,
                           outline="#ff3b6b" if k == self.sel else self.COLORS[k], width=2)

    def draw_loupe(self):
        x, y = self.pts[self.sel]
        half = self.LOUPE / self.ZOOM / 2 / self.s
        crop = self.photo.crop((int(x - half), int(y - half), int(x + half), int(y + half))
                               ).resize((self.LOUPE, self.LOUPE), Image.NEAREST)
        self._loupe = ImageTk.PhotoImage(crop)
        self.loupe.delete("all")
        self.loupe.create_image(0, 0, image=self._loupe, anchor="nw")
        c = self.LOUPE / 2
        self.loupe.create_line(c, 0, c, self.LOUPE, fill="#ff3b6b")
        self.loupe.create_line(0, c, self.LOUPE, c, fill="#ff3b6b")

    def preview_soon(self):
        if self._job:
            self.after_cancel(self._job)
        self._job = self.after(250, self.preview)

    def preview(self):
        self.gen += 1
        gen, meta, photo, size = self.gen, self.meta(), self.photo, self.test_size()   # Tk values: read here
        if meta["measure"]["inches"] <= 0:
            self.hint.config(text="Type the measuring line's length in inches.")
            return
        art = self.art if self.art is not None else sample_art("portrait")

        def work():
            fr = pm.room_frame(meta)
            try:
                return fr, pm.render_room(art, photo, meta, pm.oriented(size, art)), ""
            except pm.TooBig as e:
                return fr, None, str(e)

        def done(res):
            fr, im, err = res
            if gen != self.gen or not self.winfo_exists():
                return
            self.scale_lbl.config(text=f"Free wall: {fr['W']:.0f} × {fr['H']:.0f}″   ({fr['ppi']:.1f} px per inch)")
            self.hint.config(text=err)
            if im is not None:
                self._prev = thumb(im, (440, 330))
                self.prev.config(image=self._prev, text="")

        self.app.run(work, done)

    # ---- editing
    def press(self, e):
        k = min(range(len(self.pts)), key=lambda k: (self.pts[k][0] * self.s - e.x) ** 2 + (self.pts[k][1] * self.s - e.y) ** 2)
        self.drag = True
        self.select(k)
        self.move(e)

    def move(self, e):
        if not self.drag:
            return
        self.pts[self.sel] = (min(max(e.x / self.s, 0), self.photo.width - 1),
                              min(max(e.y / self.s, 0), self.photo.height - 1))
        self.redraw()
        self.draw_loupe()

    def release(self, _e):
        self.drag = False
        self.preview()

    def nudge(self, dx, dy, n):
        x, y = self.pts[self.sel]
        self.pts[self.sel] = (min(max(x + dx * n / self.s, 0), self.photo.width - 1),
                              min(max(y + dy * n / self.s, 0), self.photo.height - 1))
        self.redraw()
        self.draw_loupe()
        self.preview_soon()

    def pick_art(self):
        f = filedialog.askopenfilename(title="Painting to preview with", filetypes=PHOTO_TYPES, parent=self)
        if f:
            self.art = open_image(f)
            self.preview()

    def save(self):
        label, meta = self.label.get().strip(), self.meta()
        if not label:
            messagebox.showinfo("Room template", "Give it a name first.", parent=self)
            return
        if meta["measure"]["inches"] <= 0:
            messagebox.showinfo("Room template", "Type the measuring line's length in inches.", parent=self)
            return
        self.on_save(label, meta)
        self.destroy()


# =========================================================================== Frame Corners

class SmallPrintsTab(ttk.Frame):
    """Tick the paintings you have 8×10 prints of; Save sends only the changes to Strapi."""

    def __init__(self, master, app: App):
        super().__init__(master, padding=8)
        self.app, self.rows, self.want, self.busy = app, [], {}, False
        self.thumbs: dict[str, ImageTk.PhotoImage] = {}   # documentId -> thumbnail (kept so Tk doesn't drop it)
        ttk.Style(self).configure("Thumbs.Treeview", rowheight=self.THUMB + 8)
        top = ttk.Frame(self)
        top.pack(fill="x")
        ttk.Label(top, text="Click a painting to tick or untick it, then Save. Ticked paintings show the "
                            "8×10 print ($20 shipped) after the next Deploy Preview / Publish Live.",
                  foreground="#555").pack(side="left")
        ttk.Button(top, text="↻", width=3, command=self.load).pack(side="right")
        lf = ttk.Frame(self)
        lf.pack(fill="both", expand=True, pady=6)
        self.tv = ttk.Treeview(lf, columns=("size", "state"), show="tree headings", selectmode="none",
                               style="Thumbs.Treeview")
        self.tv.heading("#0", text="Painting")
        self.tv.heading("size", text="Size")
        self.tv.heading("state", text="")
        self.tv.column("#0", width=480)
        self.tv.column("size", width=90, anchor="center")
        self.tv.column("state", width=110)
        sb = ttk.Scrollbar(lf, command=self.tv.yview)
        self.tv.config(yscrollcommand=sb.set)
        self.tv.pack(side="left", fill="both", expand=True)
        sb.pack(side="left", fill="y")
        self.tv.bind("<ButtonRelease-1>", self.toggle)
        bot = ttk.Frame(self)
        bot.pack(fill="x")
        self.save_btn = ttk.Button(bot, text="Save", command=self.save)
        self.save_btn.pack(side="right")
        self.status = ttk.Label(bot, text="", foreground="#335")
        self.status.pack(side="left")

    THUMB = 56

    def load(self):
        self.status.config(text="Loading paintings from Strapi…")

        def done(rows):
            self.rows = rows
            self.want = {p["documentId"]: p["hasSmallPrint"] for p in rows}
            self.draw()
            self.load_thumbs([p for p in rows if p.get("thumb") and p["documentId"] not in self.thumbs])

        self.app.run(pm.small_print_list, done,
                     lambda e: (self.status.config(text="Couldn't load"), self.app.show_error(e)))

    def load_thumbs(self, rows):
        from concurrent.futures import ThreadPoolExecutor

        def one(p):
            try:
                im = pm.fetch(p["thumb"]).convert("RGB")
            except Exception:   # a missing thumbnail just leaves the row without one
                return
            im = ImageOps.pad(im, (self.THUMB, self.THUMB), color=(240, 240, 240))
            self.app.call(self.set_thumb, p["documentId"], im)

        def work():
            with ThreadPoolExecutor(8) as ex:
                list(ex.map(one, rows))

        self.app.run(work, lambda _r: None, lambda _e: None)

    def set_thumb(self, iid, im):
        self.thumbs[iid] = ImageTk.PhotoImage(im)
        if self.tv.exists(iid):
            self.tv.item(iid, image=self.thumbs[iid])

    def draw(self):
        self.tv.delete(*self.tv.get_children())
        for p in self.rows:
            on = self.want[p["documentId"]]
            size = pm.painting_size(p)
            changed = on != p["hasSmallPrint"]
            extra = {"image": self.thumbs[p["documentId"]]} if p["documentId"] in self.thumbs else {}
            self.tv.insert("", "end", iid=p["documentId"], **extra,
                           text=("☑  " if on else "☐  ") + (p.get("title") or p["slug"]).replace(" - Original Art", ""),
                           values=(f"{size[0]:g} × {size[1]:g}", ("changed" if changed else "")
                                   + ("" if p["live"] else "  (draft)")))
        n = sum(self.want.values())
        todo = sum(self.want[p["documentId"]] != p["hasSmallPrint"] for p in self.rows)
        self.status.config(text=f"{n} ticked" + (f" · {todo} unsaved change(s)" if todo else ""))

    def toggle(self, e):
        iid = self.tv.identify_row(e.y)
        if iid and not self.busy:
            self.want[iid] = not self.want[iid]
            self.draw()
            self.tv.see(iid)

    def save(self):
        todo = [p for p in self.rows if self.want[p["documentId"]] != p["hasSmallPrint"]]
        if not todo or self.busy:
            return
        self.busy = True
        self.save_btn.config(state="disabled")
        want = dict(self.want)

        def work():
            for n, p in enumerate(todo, 1):
                self.app.call(self.status.config, {"text": f"Saving {n}/{len(todo)}…"})
                pm.set_small_print(p, want[p["documentId"]])
            return len(todo)

        def done(n):
            self.busy = False
            self.save_btn.config(state="normal")
            self.draw()
            self.status.config(text=f"Saved {n} change(s). The site shows them after the next Deploy Preview / Publish Live.")

        def fail(e):
            self.busy = False
            self.save_btn.config(state="normal")
            self.draw()
            self.app.show_error(e)

        self.app.run(work, done, fail)


class HoldButton(tk.Canvas):
    """A button you press and hold: a bar fills over `seconds`; letting go early cancels."""

    def __init__(self, master, text: str, command, seconds: float = 1.5, width: int = 340, color: str = "#b3261e"):
        super().__init__(master, width=width, height=34, highlightthickness=0, bg="#f4f4f4", cursor="hand2")
        self.command, self.seconds, self.color, self.w = command, seconds, color, width
        self._t0, self._job, self.enabled = None, None, True
        self.box = self.create_rectangle(1, 1, width - 1, 33, outline=color, width=2)
        self.fill = self.create_rectangle(2, 2, 2, 32, outline="", fill="#f8d7d4")   # pale wash behind the text
        self.bar = self.create_rectangle(2, 26, 2, 32, outline="", fill=color)       # the progress strip
        self.label = self.create_text(width // 2, 15, text=text, fill=color, font=("Segoe UI", 10, "bold"))
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<Leave>", self._release)

    def set_text(self, text: str):
        self.itemconfig(self.label, text=text)

    def set_enabled(self, on: bool):
        self.enabled = on
        c = self.color if on else "#aaa"
        self.itemconfig(self.box, outline=c)
        self.itemconfig(self.label, fill=c)
        self.config(cursor="hand2" if on else "arrow")

    def _press(self, _e):
        if self.enabled and self._job is None:
            self._t0 = time.time()
            self._tick()

    def _tick(self):
        k = min(1.0, (time.time() - self._t0) / self.seconds)
        x = 2 + (self.w - 4) * k
        self.coords(self.fill, 2, 2, x, 32)
        self.coords(self.bar, 2, 26, x, 32)
        if k >= 1.0:
            self._job = None
            self._reset()
            self.command()
        else:
            self._job = self.after(20, self._tick)

    def _release(self, _e=None):
        if self._job is not None:
            self.after_cancel(self._job)
            self._job = None
            self._reset()

    def _reset(self):
        self.coords(self.fill, 2, 2, 2, 32)
        self.coords(self.bar, 2, 26, 2, 32)
        self.itemconfig(self.label, fill=self.color if self.enabled else "#aaa")


class OrdersTab(ttk.Frame):
    """Website orders from Stripe. Pick one to see the label address; mark it shipped (with a tracking number)
    and that's saved on the Stripe payment, so the list always knows what's left to send."""

    def __init__(self, master, app: App):
        super().__init__(master, padding=8)
        self.app, self.rows, self.shown, self.cur = app, [], [], None
        self.want: str | None = None   # order to select once loaded (from the tray)
        self.loaded_at = 0.0
        self.after(5 * 60 * 1000, self._auto)   # Stripe only (free); Strapi/Railway isn't touched
        app.bind("<FocusIn>", lambda e: e.widget is app and self.rows and time.time() - self.loaded_at > 60
                 and self.load(quiet=True), add="+")
        top = ttk.Frame(self)
        top.pack(fill="x")
        self.only_open = tk.BooleanVar(value=True)
        ttk.Checkbutton(top, text="Only orders not shipped yet", variable=self.only_open, command=self.draw
                        ).pack(side="left")
        ttk.Button(top, text="↻", width=3, command=self.load).pack(side="right")
        self.mode = tk.Label(top, text="", fg="white", bg="#b3261e", font=("Segoe UI", 9, "bold"))
        self.mode.pack(side="right", padx=8)
        body = ttk.Frame(self)
        body.pack(fill="both", expand=True, pady=6)
        lf = ttk.Frame(body)
        lf.pack(side="left", fill="both", expand=True)
        cols = (("date", "Date", 90), ("item", "Piece", 210), ("kind", "What", 80), ("who", "Buyer", 150),
                ("total", "Total", 70), ("state", "Status", 110))
        self.tv = ttk.Treeview(lf, columns=[c for c, _, _ in cols], show="headings", selectmode="browse")
        for c, label, w in cols:
            self.tv.heading(c, text=label)
            self.tv.column(c, width=w, anchor="e" if c == "total" else "w")
        self.tv.tag_configure("open", foreground="#9a3412")
        self.tv.tag_configure("done", foreground="#555")
        sb = ttk.Scrollbar(lf, command=self.tv.yview)
        self.tv.config(yscrollcommand=sb.set)
        self.tv.pack(side="left", fill="both", expand=True)
        sb.pack(side="left", fill="y")
        self.tv.bind("<<TreeviewSelect>>", lambda e: self.show())

        right = ttk.Frame(body, width=380)
        right.pack(side="left", fill="y", padx=(12, 0))
        right.pack_propagate(False)
        self.head = ttk.Label(right, text="Pick an order", font=("Segoe UI", 13, "bold"), wraplength=370)
        self.head.pack(anchor="w")
        self.sub = ttk.Label(right, text="", foreground="#555", wraplength=370, justify="left")
        self.sub.pack(anchor="w", pady=(0, 6))
        self.pic = ttk.Label(right)
        self.pic.pack(anchor="w")
        ttk.Label(right, text="Ship to").pack(anchor="w", pady=(8, 0))
        self.addr = tk.Text(right, height=6, width=44, font=("Segoe UI", 10), relief="solid", borderwidth=1)
        self.addr.pack(anchor="w", fill="x")
        row = ttk.Frame(right)
        row.pack(fill="x", pady=4)
        ttk.Button(row, text="Copy address", command=self.copy_address).pack(side="left")
        ttk.Button(row, text="Open in Stripe", command=lambda: self.cur and webbrowser.open(orders.dashboard_url(self.cur))
                   ).pack(side="left", padx=6)
        sf = ttk.LabelFrame(right, text="Shipping", padding=6)
        sf.pack(fill="x", pady=(8, 0))
        row = ttk.Frame(sf)
        row.pack(fill="x")
        ttk.Label(row, text="Tracking #").pack(side="left")
        self.tracking = tk.StringVar()
        ttk.Entry(row, textvariable=self.tracking, width=26).pack(side="left", padx=6, fill="x", expand=True)
        row = ttk.Frame(sf)
        row.pack(fill="x", pady=(6, 0))
        self.ship_btn = ttk.Button(row, text="Mark shipped", command=lambda: self.ship(True))
        self.ship_btn.pack(side="left")
        self.unship_btn = ttk.Button(row, text="Not shipped", command=lambda: self.ship(False))
        self.unship_btn.pack(side="left", padx=6)
        self.track_btn = ttk.Button(row, text="Track", command=lambda: self.cur and self.cur["tracking"]
                                    and webbrowser.open(orders.tracking_url(self.cur["tracking"])))
        self.track_btn.pack(side="left")
        rf = ttk.LabelFrame(right, text="Refund", padding=6)
        rf.pack(fill="x", pady=(8, 0))
        row = ttk.Frame(rf)
        row.pack(fill="x")
        ttk.Label(row, text="Amount  $").pack(side="left")
        self.refund_amt = tk.StringVar()
        self.refund_amt.trace_add("write", lambda *_: self._refund_label())
        ttk.Entry(row, textvariable=self.refund_amt, width=10).pack(side="left")
        ttk.Label(row, text="(less = partial refund)", foreground="#777").pack(side="left", padx=6)
        self.release = tk.BooleanVar(value=True)
        self.release_cb = ttk.Checkbutton(rf, text="Put the original back up for sale", variable=self.release)
        self.refund_btn = HoldButton(rf, "Pick an order", self.do_refund)
        self.refund_btn.set_enabled(False)
        self.refund_ok: bool | None = None   # does the Stripe key allow refunds (checked on load)
        self.refunding = False
        self.refund_btn.pack(anchor="w", pady=(6, 0))
        self.status = ttk.Label(self, text="", foreground="#335")
        self.status.pack(anchor="w")

    # ---- loading
    def _auto(self):
        if self.rows:
            self.load(quiet=True)
        self.after(5 * 60 * 1000, self._auto)

    def load(self, quiet: bool = False):
        self.loaded_at = time.time()
        if not quiet:
            self.status.config(text="Loading orders from Stripe…")

        def done(rows):
            if self.cur:   # keep the open order as is (don't wipe a tracking number being typed)
                rows = [self.cur if o["id"] == self.cur["id"] else o for o in rows]
            self.rows = rows
            if self.refund_ok is None or not quiet:
                pi = next((o["pi"] for o in rows if o.get("pi")), None)
                self.app.run(lambda: orders.can_refund(pi), can, lambda e: can(False))
            test = orders.test_mode()
            self.mode.config(text="  TEST MODE: test orders only (add STRIPE_ADMIN_KEY to .env.railway)  " if test else "")
            self.draw()

        def can(ok):
            self.refund_ok = ok
            self._refund_label()

        self.app.run(orders.orders, done, (lambda e: log(f"Order refresh failed: {e}")) if quiet else
                     (lambda e: (self.status.config(text="Couldn't load orders"), self.app.show_error(e))))

    def draw(self):
        keep = self.cur["id"] if self.cur else None
        self.shown = [o for o in self.rows if not (self.only_open.get() and (o["shipped"] or o["refunded"]))]
        self.tv.delete(*self.tv.get_children())
        for o in self.shown:
            part = o["refunded"] and o.get("refunded_amount", 0) < o["total"]
            state = ("part refunded" if part else "refunded") if o["refunded"] else \
                f"shipped {o['shipped']}" if o["shipped"] else "TO SHIP"
            self.tv.insert("", "end", iid=o["id"], tags=("done" if o["shipped"] or o["refunded"] else "open",),
                           values=(o["date"].strftime("%Y-%m-%d"), o["title"], o["variant"], o["name"],
                                   f"${o['total']:,.2f}", state))
        todo = sum(1 for o in self.rows if not o["shipped"] and not o["refunded"])
        self.status.config(text=f"{len(self.rows)} orders · {todo} to ship")
        if self.want and self.tv.exists(self.want):
            keep, self.want = self.want, None
        if keep and self.tv.exists(keep):
            self.tv.selection_set(keep)
            self.tv.see(keep)

    # ---- one order
    def show(self):
        sel = self.tv.selection()
        o = next((o for o in self.rows if sel and o["id"] == sel[0]), None)
        if o is None or o is self.cur:
            return
        self.show_order(o)

    def show_order(self, o: dict):
        self.cur = o
        self.head.config(text=f"{o['title']}: {o['variant']}")
        self.sub.config(text=f"{o['date']:%Y-%m-%d %H:%M} · ${o['total']:,.2f} {o['currency']}"
                             + (f" · REFUNDED ${o.get('refunded_amount', 0):,.2f}" if o["refunded"] else "")
                             + f"\n{o['email']}" + (f" · {o['phone']}" if o["phone"] else ""))
        self.addr.delete("1.0", "end")
        self.addr.insert("1.0", orders.address_text(o))
        self.tracking.set(o["tracking"])
        left = max(0.0, o["total"] - o.get("refunded_amount", 0))
        self.refund_amt.set(f"{left:.2f}")
        if o.get("original"):
            self.release.set(True)
            self.release_cb.pack(anchor="w", before=self.refund_btn, pady=(4, 0))
        else:
            self.release_cb.pack_forget()
        self._refund_label()
        self.ship_btn.config(text="Update tracking" if o["shipped"] else "Mark shipped")
        self.pic.config(image="", text="")
        if o["slug"]:
            def got(im, o=o):
                if o is self.cur and im is not None:
                    self._pic = thumb(im, (360, 220))
                    self.pic.config(image=self._pic)

            def fetch(slug=o["slug"]):
                p = pm.product(slug)
                return pm.fetch(p["images"][0]["url"]).convert("RGB") if p and p.get("images") else None

            self.app.run(fetch, got, lambda e: None)

    def _refund_label(self):
        """Grey the refund button out unless this order can really be refunded right now, and say why."""
        o, b = self.cur, self.refund_btn
        left = max(0.0, o["total"] - o.get("refunded_amount", 0)) if o else 0.0
        try:
            amt = round(float(self.refund_amt.get()), 2)
        except ValueError:
            amt = None
        why = ("Pick an order" if not o
               else "Refunding…" if self.refunding
               else "No Stripe payment to refund" if not o.get("pi")
               else "Fully refunded" if left <= 0
               else "Checking the Stripe key…" if self.refund_ok is None
               else "Key can't refund (Stripe key: Charges: Write)" if not self.refund_ok
               else "Type an amount" if amt is None or amt <= 0
               else f"At most ${left:,.2f}" if amt > left + 0.005
               else None)
        b.set_enabled(why is None)
        b.set_text(why or f"Hold to refund ${amt:,.2f}" + (" (all)" if abs(amt - left) < 0.005 else ""))

    def do_refund(self):
        o = self.cur
        if not o:
            return
        left = max(0.0, o["total"] - o.get("refunded_amount", 0))
        try:
            amt = round(float(self.refund_amt.get()), 2)
        except ValueError:
            return
        if not 0 < amt <= left + 0.005:
            messagebox.showinfo("Refund", f"Refund between $0.01 and ${left:,.2f}.")
            return
        full = abs(amt - left) < 0.005 and o.get("refunded_amount", 0) == 0
        release = bool(o.get("original")) and self.release.get()   # Tk values: read here
        self.refunding = True
        self._refund_label()
        self.status.config(text="Refunding…")

        def done(_r):
            self.refunding = False
            self.draw()              # a refunded order leaves the "not shipped yet" list…
            self.show_order(o)       # …but stays open here, showing it's refunded
            msg = f"Refunded ${amt:,.2f} to {o['name'] or o['email']}."
            if release:
                msg += "\n\nThe original is for sale again on the website (untick SOLD in Strapi if you ticked it)."
            msg += "\n\nStripe returns the money to their card; it can take 5–10 days to show on their statement."
            self.status.config(text=f"{o['title']}: refunded ${amt:,.2f}")
            messagebox.showinfo("Refunded", msg)

        def fail(e):
            self.refunding = False
            self._refund_label()
            self.status.config(text="Refund failed")
            self.app.show_error(e)

        self.app.run(lambda: orders.refund(o, None if full else amt, release), done, fail)

    def copy_address(self):
        if self.cur:
            self.clipboard_clear()
            self.clipboard_append(orders.address_text(self.cur))
            self.status.config(text="Address copied")

    def ship(self, shipped: bool):
        o = self.cur
        if not o:
            return
        tracking = self.tracking.get()   # Tk values: read here

        def done(_r):
            self.draw()
            self.ship_btn.config(text="Update tracking" if o["shipped"] else "Mark shipped")
            self.status.config(text=f"{o['title']}: " + (f"shipped {o['shipped']}" if shipped else "back to not shipped")
                               + " (saved in Stripe)")

        self.app.run(lambda: orders.mark_shipped(o, tracking, shipped), done, self.app.show_error)


class FramesTab(ttk.Frame):
    def __init__(self, master, app: App):
        super().__init__(master, padding=12)
        self.app = app
        self.photos: list[str] = []
        ttk.Label(self, text="Straighten photos of framed paintings: drag the corner dots onto the frame's "
                             "outer corners. Several photos (a triptych) hang side by side.",
                  foreground="#444", wraplength=900, justify="left").pack(anchor="w")
        new = ttk.LabelFrame(self, text="New", padding=8)
        new.pack(fill="x", pady=10)
        row = ttk.Frame(new)
        row.pack(fill="x")
        ttk.Label(row, text="Name").pack(side="left")
        self.name = tk.StringVar()
        ttk.Entry(row, textvariable=self.name, width=36).pack(side="left", padx=6)
        ttk.Label(row, text="e.g. station_beach_framed_01: the product needs a photo whose file name starts "
                            "with this", foreground="#777").pack(side="left")
        row = ttk.Frame(new)
        row.pack(fill="x", pady=6)
        ttk.Button(row, text="Pick photos…", command=self.pick).pack(side="left")
        self.chosen = ttk.Label(row, text="none yet", foreground="#555")
        self.chosen.pack(side="left", padx=8)
        ttk.Button(new, text="Open the corner picker", command=self.open_new).pack(anchor="w")

        old = ttk.LabelFrame(self, text="Saved", padding=8)
        old.pack(fill="both", expand=True)
        self.lb = tk.Listbox(old, height=10, activestyle="none")
        self.lb.pack(fill="both", expand=True)
        self.lb.bind("<Double-1>", lambda e: self.reopen())
        row = ttk.Frame(old)
        row.pack(fill="x", pady=(6, 0))
        ttk.Button(row, text="Reopen", command=self.reopen).pack(side="left")
        ttk.Button(row, text="↻", width=3, command=self.refresh).pack(side="left", padx=6)
        ttk.Label(self, text="Saving writes public/framed/NAME.webp and updates src/lib/images.ts: commit those, "
                             "push to develop, then Deploy Preview.", foreground="#777").pack(anchor="w", pady=(8, 0))
        self.refresh()

    def refresh(self):
        self.saved = sorted(p.stem for p in CORNERS.glob("*.json")) if CORNERS.exists() else []
        self.lb.delete(0, "end")
        for n in self.saved:
            try:
                k = len(json.loads((CORNERS / f"{n}.json").read_text(encoding="utf-8")).get("photos", []))
            except (OSError, ValueError):
                k = "?"
            self.lb.insert("end", f"{n}    ({k} photo{'s' if k != 1 else ''})")

    def pick(self):
        fs = filedialog.askopenfilenames(title="Photos of the framed painting(s), left to right",
                                         filetypes=PHOTO_TYPES)
        if fs:
            self.photos = [str(Path(f).resolve()) for f in fs]
            self.chosen.config(text=", ".join(Path(f).name for f in self.photos))

    def launch(self, args: list[str]):
        exe = str(PYW if PYW.exists() else sys.executable)
        subprocess.Popen([exe, str(FRAMES / "corner_picker.py"), *args], cwd=str(FRONTEND), creationflags=NO_WINDOW)
        self.after(3000, self.refresh)

    def open_new(self):
        name = self.name.get().strip()
        if not name or not self.photos:
            messagebox.showinfo("Frame Corners", "Give it a name and pick the photo(s) first.")
            return
        if not all(c.isalnum() or c in "_-" for c in name):
            messagebox.showinfo("Frame Corners", "Use letters, numbers, _ and - only in the name.")
            return
        self.launch([name, *self.photos])

    def reopen(self):
        sel = self.lb.curselection()
        if sel:
            self.launch([self.saved[sel[0]]])


def main():
    app = App()
    if "--orders" in sys.argv:   # from the tray: open on the Orders tab (and on this order, if given)
        i = sys.argv.index("--orders")
        app.orders.want = sys.argv[i + 1] if len(sys.argv) > i + 1 else None
    app.mainloop()


if __name__ == "__main__":
    main()
