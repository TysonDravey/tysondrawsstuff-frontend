"""
"Artist holding the poster" photos for any painting.

Each template is a photo of someone holding a blank sheet, in its own folder under mockup/templates/NAME/:
photo.png, mask.png (where the sheet shows, fingers cut out), shade.png (the room light on the sheet) and
template.json (label and the sheet's four corners). `make` prints the painting onto the sheet: the whole
sheet covered corner to corner, shaded by the room light, fingers kept on top. New templates are made in the
Photo Tools window (tools/photo_tools/photo_tools.py: Templates > New template) by dragging four dots onto
the sheet's corners; the sheet can be at an angle. A template can also be a WALL one (a room photo with a
picture or frame hanging): then the whole area between the dots is replaced, lit like the wall around it.

    tools\\venv\\Scripts\\python tools\\etsy\\poster_mockup.py templates            # list them
    tools\\venv\\Scripts\\python tools\\etsy\\poster_mockup.py build [NAME…]       # redo mask/shade after changing a photo
    tools\\venv\\Scripts\\python tools\\etsy\\poster_mockup.py make SLUG [SLUG…] [--template NAME]
        # writes mockups_out/SLUG-poster.jpg (default template: the studio one that fits the painting's shape)
    tools\\venv\\Scripts\\python tools\\etsy\\poster_mockup.py missing             # posters with no poster photo in Strapi
    tools\\venv\\Scripts\\python tools\\etsy\\poster_mockup.py publish [SLUG…] [--template NAME | --rotate]
                                                       [--replace-printful] [--redo] [--go]
        # add a studio photo to the products in Strapi (dry run unless --go). Products that already have a
        # studio photo are skipped, unless --redo (then only the photo from that same template is replaced).
        # --rotate takes turns through the templates that fit; --replace-printful also unlinks the old
        # Printful "*poster*" photo (it stays in the Strapi media library).

Uploaded files are named SLUG-studio-poster--TEMPLATE.jpg (older ones SLUG-studio-poster.jpg, made with the
two original studio templates). The site's ?view=poster opens on the first photo named *studio-poster*.
"""
from __future__ import annotations

import io
import json
import re
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import requests
from PIL import Image, ImageDraw, ImageFilter, ImageOps

try:
    import pillow_heif
    pillow_heif.register_heif_opener()
except ImportError:
    pass

HERE = Path(__file__).resolve().parent
TPL = HERE / "mockup"            # templates (committed)
TEMPLATES = TPL / "templates"
OUT = HERE / "mockups_out"       # generated images (git-ignored)
STRAPI = "https://cms.tysondrawsstuff.com"
LONG_SIDE = 1536                 # new template photos are scaled to this (the mask/light filters are tuned for it)
STUDIO_TAG = "studio-poster"     # in the uploaded file name, so reruns can find (and replace) our own photos


# --------------------------------------------------------------------------- Strapi

def product(slug: str) -> dict | None:
    r = requests.get(STRAPI + "/api/products", timeout=60, params={
        "filters[slug][$eq]": slug, "populate[images][fields][0]": "name", "populate[images][fields][1]": "url"})
    data = r.json().get("data") if r.ok else None
    return data[0] if data else None


def fetch(url: str) -> Image.Image:
    url = url if url.startswith("http") else STRAPI + url
    r = requests.get(url, timeout=120)
    r.raise_for_status()
    return Image.open(io.BytesIO(r.content))


def poster_photo(p: dict) -> dict | None:
    """An existing "poster" photo in Strapi (named *poster*), if the product has one."""
    return next((i for i in (p.get("images") or [])[1:] if "poster" in i["name"].lower()), None)


SMALL_PREFIX = "8x10-"          # templates of someone holding an 8×10 print are named 8x10-…
SMALL_TAG = "studio-8x10"


def is_small(t: "Template") -> bool:
    return t.name.startswith(SMALL_PREFIX)


def upload_name(slug: str, t: "Template") -> str:
    # Room and 8×10 photos get their own tags: the site's ?view=poster opens on the first *studio-poster*
    # photo, and ?view=8x10 on the first *studio-8x10* one.
    tag = "room-photo" if t.kind == "room" else SMALL_TAG if is_small(t) else STUDIO_TAG
    return f"{slug}-{tag}--{t.name}.jpg"


def template_of(image_name: str) -> str | None:
    """Which template made this Strapi photo: its name, "legacy" for the older SLUG-studio-poster.jpg files
    (made with the original studio templates), or None for photos that aren't ours."""
    stem = image_name.rsplit(".", 1)[0]
    if "-room-photo--" in stem:
        return stem.split("-room-photo--", 1)[1]
    if f"-{SMALL_TAG}--" in stem:
        return stem.split(f"-{SMALL_TAG}--", 1)[1]
    if f"-{STUDIO_TAG}--" in stem:
        return stem.split(f"-{STUDIO_TAG}--", 1)[1]
    return "legacy" if STUDIO_TAG in stem else None


def made_by(image_name: str, t: "Template") -> bool:
    name = template_of(image_name)
    return name == t.name or (t.legacy and name == "legacy")


# --------------------------------------------------------------------------- templates

@dataclass
class Template:
    name: str
    label: str
    corners: list            # [[x, y]] TL, TR, BR, BL on photo.png
    rect: list | None        # [x, y, w, h] for the original front-on templates (drawn the old way, pixel-exact)
    legacy: bool
    kind: str = "sheet"      # sheet (held), wall (picture on a wall replaced), room (empty wall, true size)

    @property
    def dir(self) -> Path:
        return TEMPLATES / self.name

    @property
    def size(self) -> tuple[float, float]:
        return quad_size(self.corners)

    @property
    def orientation(self) -> str:
        if self.kind == "room":
            return "any"
        w, h = self.size
        return shape_of(w, h)


def quad_size(c: list) -> tuple[float, float]:
    """Sheet width and height from its corners TL, TR, BR, BL (average of opposite edges)."""
    d = lambda p, q: float(np.hypot(p[0] - q[0], p[1] - q[1]))  # noqa: E731
    return (d(c[0], c[1]) + d(c[3], c[2])) / 2, (d(c[0], c[3]) + d(c[1], c[2])) / 2


def shape_of(w: float, h: float) -> str:
    return "landscape" if w > h * 1.05 else "portrait"


def templates() -> list[Template]:
    out = []
    for d in sorted(TEMPLATES.iterdir()) if TEMPLATES.exists() else []:
        f = d / "template.json"
        if not f.exists():
            continue
        m = json.loads(f.read_text(encoding="utf-8"))
        out.append(Template(d.name, m.get("label") or d.name, m["corners"], m.get("rect"), bool(m.get("legacy")),
                            m.get("kind", "sheet")))
    # the original studio ones first, then the rest by name
    return sorted(out, key=lambda t: (not t.legacy, t.name))


def template(name: str) -> Template:
    for t in templates():
        if t.name == name:
            return t
    raise SystemExit(f"No template called {name!r}. Have: {', '.join(t.name for t in templates())}")


def fitting(art: Image.Image) -> list[Template]:
    """Templates whose sheet has the painting's shape (portrait/landscape), plus the room ones (any shape);
    all of them if none do."""
    shape = shape_of(art.width, art.height)
    ts = templates()
    return [t for t in ts if t.orientation in (shape, "any")] or ts


def default_for(art: Image.Image) -> Template:
    return fitting(art)[0]


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "template"


# --------------------------------------------------------------------------- building a template

def whiteish(a: np.ndarray) -> np.ndarray:
    mx, mn = a.max(-1), a.min(-1)
    return (mn > 175) & ((mx - mn) < 40)


def paperish(a: np.ndarray) -> np.ndarray:
    """Looser "paper" test: pale and grey, a bit darker allowed (the sheet's rim is in shadow)."""
    mx, mn = a.max(-1), a.min(-1)
    return whiteish(a) | ((mn > 120) & ((mx - mn) < 45))


def find_sheet(white: np.ndarray) -> tuple[int, int, int, int]:
    """Bounding box of the blank sheet: the biggest region whose rows and columns are mostly white."""
    rows = np.where(white.mean(1) > 0.25)[0]
    cols = np.where(white.mean(0) > 0.25)[0]
    y0, y1, x0, x1 = rows[0], rows[-1], cols[0], cols[-1]
    # Tighten each edge to where the sheet really is (the window/lamp glare is white too).
    band = white[y0:y1 + 1]
    col_frac = band.mean(0)
    xs = np.where(col_frac > 0.85)[0]
    x0, x1 = xs[0], xs[-1]
    row_frac = white[:, x0:x1 + 1].mean(1)
    ys = np.where(row_frac > 0.85)[0]
    y0, y1 = ys[0], ys[-1]
    return int(x0), int(y0), int(x1 - x0 + 1), int(y1 - y0 + 1)


def smooth(x: np.ndarray, r: int = 20, passes: int = 3) -> np.ndarray:
    """Soft blur (repeated box filter ≈ Gaussian) for float arrays."""
    for _ in range(passes):
        for axis in (0, 1):
            c = np.cumsum(np.pad(x, [(r + 1, r) if i == axis else (0, 0) for i in range(2)], mode="edge"),
                          axis=axis)
            x =(np.take(c, range(2 * r + 1, c.shape[axis]), axis=axis)
                 - np.take(c, range(0, c.shape[axis] - 2 * r - 1), axis=axis)) / (2 * r + 1)
    return x


def grow_sheet(a: np.ndarray, x0: int, y0: int, w: int, h: int):
    """Push each edge out to the real paper edge. Returns the rectangle and the paper mask."""
    paper = paperish(a)
    x1, y1 = x0 + w - 1, y0 + h - 1
    for _ in range(60):
        moved = False
        if x0 > 0 and paper[y0:y1 + 1, x0 - 1].mean() > 0.5:
            x0 -= 1; moved = True
        if x1 < a.shape[1] - 1 and paper[y0:y1 + 1, x1 + 1].mean() > 0.5:
            x1 += 1; moved = True
        if y0 > 0 and paper[y0 - 1, x0:x1 + 1].mean() > 0.5:
            y0 -= 1; moved = True
        if y1 < a.shape[0] - 1 and paper[y1 + 1, x0:x1 + 1].mean() > 0.5:
            y1 += 1; moved = True
        if not moved:
            break
    return x0, y0, x1 - x0 + 1, y1 - y0 + 1, paper


def find_sheet_corners(photo: Image.Image) -> list[list[float]] | None:
    """The corners of a blank white sheet in the photo (the biggest white rectangle), or None."""
    W, H = photo.size
    try:
        a = np.asarray(photo.convert("RGB")).astype(float)
        x0, y0, w, h = find_sheet(whiteish(a))
        x0, y0, w, h, _ = grow_sheet(a, x0, y0, w, h)
        if w > W * 0.08 and h > H * 0.08:
            return [[x0, y0], [x0 + w, y0], [x0 + w, y0 + h], [x0, y0 + h]]
    except (IndexError, ValueError):
        pass
    return None


def suggest_corners(photo: Image.Image) -> list[list[float]]:
    """Where the dots start: the white sheet if one is found, else a box in the middle."""
    W, H = photo.size
    return find_sheet_corners(photo) or [[W * .3, H * .3], [W * .7, H * .3], [W * .7, H * .7], [W * .3, H * .7]]


def load_photo(path: str | Path) -> Image.Image:
    """A photo the right way up (phone EXIF rotation), RGB, at most LONG_SIDE on its long side."""
    im = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
    s = LONG_SIDE / max(im.size)
    return im.resize((round(im.width * s), round(im.height * s)), Image.LANCZOS) if s < 1 else im


def _mask_and_shade(a: np.ndarray, sheet: np.ndarray, region: Image.Image) -> tuple[Image.Image, Image.Image]:
    """`sheet`: paper pixels inside the sheet; `region`: the sheet's outline (L, 255 inside)."""
    m = Image.fromarray(sheet.astype(np.uint8) * 255)
    m = m.filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.MinFilter(5))   # fill paper-texture specks
    m = m.filter(ImageFilter.MinFilter(3)).filter(ImageFilter.MaxFilter(3))   # drop specks on fingers
    m = m.filter(ImageFilter.MaxFilter(3))   # cover the pale blended pixels at the finger edges
    m = Image.fromarray(np.minimum(np.asarray(m), np.asarray(region)))   # never past the sheet
    m = m.filter(ImageFilter.GaussianBlur(0.6))
    # Room light on the sheet: its brightness, smoothed, with the fingers filled in from around them.
    lum = a.mean(-1) * sheet
    num, den = smooth(lum), smooth(sheet.astype(float))
    shade = np.where(den > 0.05, num / np.maximum(den, 1e-3), 235.0) / 240.0
    shade = np.clip(shade, 0.7, 1.04)
    return m, Image.fromarray(np.clip(shade * 200, 0, 255).astype(np.uint8))


SHEET, WALL = "sheet", "wall"   # template kinds: a held blank sheet / a painting or frame on a wall
WALL_DEFAULTS = {"brightness": 0.95, "light": 0.5}


def paper_share(photo: Image.Image, corners: list) -> float:
    """How much of the area between the corners looks like blank paper (near 1 for a held sheet)."""
    region = Image.new("L", photo.size, 0)
    ImageDraw.Draw(region).polygon([tuple(p) for p in corners], fill=255)
    inside = np.asarray(region) > 0
    if not inside.any():
        return 0.0
    return float(paperish(np.asarray(photo.convert("RGB")).astype(float))[inside].mean())


def _soft_quad(size: tuple[int, int], corners: list, k: int = 4) -> Image.Image:
    """The area between the corners, with anti-aliased edges (drawn k× larger, then scaled down)."""
    big = Image.new("L", (size[0] * k, size[1] * k), 0)
    ImageDraw.Draw(big).polygon([(x * k, y * k) for x, y in corners], fill=255)
    return big.resize(size, Image.LANCZOS)


def _wall_shade(a: np.ndarray, corners: list, brightness: float, light: float) -> Image.Image:
    """Light for a wall-hung piece. The old picture can't be used (it would print through), so the wall
    just outside the frame is read and carried across the area: a spotlight above gives a glow at the top.
    `light` 0 = flat, 1 = the full wall gradient; `brightness` scales it all."""
    lum = a.mean(-1)
    inside = np.asarray(_soft_quad((a.shape[1], a.shape[0]), corners, 1)) > 0
    w, h = quad_size(corners)
    k = max(6, round(min(w, h) * 0.06))
    near = smooth(inside.astype(float), r=k, passes=1) > 1e-3        # inside + a band k px around it
    edge = smooth(inside.astype(float), r=3, passes=1) > 1e-3        # skip the frame's own edge
    ring = near & ~edge
    r = max(20, round(max(w, h) / 5))   # 3 passes reach ~3r: past the middle, so the whole area gets the wall light
    num, den = smooth(lum * ring, r=r), smooth(ring.astype(float), r=r)
    field = np.where(den > 1e-9, num / np.maximum(den, 1e-9), np.nan)
    mean = np.nanmean(field[inside]) if np.isfinite(field[inside]).any() else 1.0
    rel = np.nan_to_num(field / max(mean, 1e-3), nan=1.0)
    shade = np.clip(brightness * (1 + light * (rel - 1)), 0.4, 1.25)
    return Image.fromarray(np.clip(shade * 200, 0, 255).astype(np.uint8))


EDGE_PX = 6   # how deep (px) along each edge the painting's colour is sampled


def _segment_dist(px: np.ndarray, p, q) -> np.ndarray:
    p, q = np.asarray(p, float), np.asarray(q, float)
    d = q - p
    t = np.clip(((px - p) @ d) / max(d @ d, 1e-9), 0, 1)
    return np.hypot(*(px - (p + t[:, None] * d)).T)


def canvas_sides(photo: Image.Image, corners: list) -> dict | None:
    """The old picture's canvas sides and rim just outside the corners (a gallery-wrapped canvas shows its
    side; the dots rarely sit exactly on the edge). Pixels there that have the colour of the old picture's
    nearest edge are recoloured to the new painting's edge in render(); a frame or the wall won't match, so
    they stay. Returns {"edge": per-pixel nearest edge 1-4 (0 = none), "weight": 0-1, "old": edge colours}."""
    a = np.asarray(photo.convert("RGB")).astype(float)
    H, W = a.shape[:2]
    inside = np.asarray(_soft_quad((W, H), corners, 1)) > 0
    w, h = quad_size(corners)
    k = max(4, round(min(w, h) * 0.035))
    band = (smooth(inside.astype(float), r=k, passes=1) > 1e-3) & ~inside
    ys, xs = np.nonzero(band)
    yi, xi = np.nonzero(inside)
    if not len(ys) or not len(yi):
        return None
    edges = [(corners[i], corners[(i + 1) % 4]) for i in range(4)]   # top, right, bottom, left
    # the old picture's colour along each edge (just inside it)
    pin = np.stack([xi, yi], 1).astype(float)
    din = np.stack([_segment_dist(pin, p, q) for p, q in edges])
    old = []
    for i in range(4):
        sel = (din[i] <= EDGE_PX) & (din[i] == din.min(0))
        old.append(a[yi[sel], xi[sel]].mean(0) if sel.any() else a[yi, xi].mean(0))
    old = np.array(old)
    # nearest edge for each band pixel, and how much it looks like that edge (hue/saturation, not brightness:
    # the side is in shadow)
    pb = np.stack([xs, ys], 1).astype(float)
    dist = np.stack([_segment_dist(pb, p, q) for p, q in edges])
    near = dist.argmin(0)
    pix = a[ys, xs]
    # Same hue as the old edge, and about as colourful (the side is in shadow, so darker and often deeper
    # in colour: brightness and depth are ignored). Greyish walls and frames don't qualify.
    def hue_sat(c):
        mx, mn = c.max(-1), c.min(-1)
        dl = np.maximum(mx - mn, 1e-6)
        r, g, b = c[..., 0], c[..., 1], c[..., 2]
        hue = np.where(mx == r, ((g - b) / dl) % 6, np.where(mx == g, (b - r) / dl + 2, (r - g) / dl + 4)) * 60
        return hue, (mx - mn) / np.maximum(mx, 1e-6)
    hp, sp = hue_sat(pix)
    ho, so = hue_sat(old)
    dh = np.abs((hp - ho[near] + 180) % 360 - 180)
    like = (np.clip((35 - dh) / 20, 0, 1)                      # within 15° of the old edge's hue, gone by 35°
            * np.clip((sp - 0.65 * so[near]) / (0.2 * so[near] + 1e-6), 0, 1)  # about as colourful (a wall
            #                                       tinted by the old picture's glow is much less so)
            * (so[near] > 0.25) * (pix.max(1) > 12))            # old edge grey / pixel black: can't tell
    fade = np.clip(1.5 - dist.min(0) / k, 0, 1)                         # soften towards the band's outside
    # A canvas side only shows on an edge nearer the camera, which looks longer than the opposite edge.
    # Other edges just have a hairline rim (the dots are never exactly on the edge): keep to that there, or
    # the wall's glow around the picture gets tinted too.
    dmin = dist.min(0)
    lengths = [float(np.hypot(q[0] - p[0], q[1] - p[1])) for p, q in edges]
    for i in range(4):
        if lengths[i] < lengths[(i + 2) % 4] * 1.02:    # not the nearer of the pair: no side visible here
            like[(near == i) & (dmin > 4)] = 0
    edge = np.zeros((H, W), np.uint8)
    weight = np.zeros((H, W), float)
    edge[ys, xs] = near + 1
    weight[ys, xs] = like * fade
    if weight.max() < 0.05:
        return None
    return {"edge": edge, "weight": smooth(weight, r=1, passes=1), "old": old.round(1).tolist()}


def save_sides(d: Path, sides: dict | None) -> None:
    for f in ("sides_edge.png", "sides_weight.png"):
        (d / f).unlink(missing_ok=True)
    if sides:
        Image.fromarray(sides["edge"]).save(d / "sides_edge.png")
        Image.fromarray(np.clip(sides["weight"] * 255, 0, 255).astype(np.uint8)).save(d / "sides_weight.png")


def load_sides(d: Path, meta: dict) -> dict | None:
    if not meta.get("sides_old") or not (d / "sides_edge.png").exists():
        return None
    return {"edge": np.asarray(Image.open(d / "sides_edge.png")),
            "weight": np.asarray(Image.open(d / "sides_weight.png")).astype(float) / 255, "old": meta["sides_old"]}


def analyse(photo: Image.Image, corners: list, kind: str = SHEET,
            brightness: float = WALL_DEFAULTS["brightness"], light: float = WALL_DEFAULTS["light"]
            ) -> tuple[Image.Image, Image.Image]:
    """Mask and shade for the area with these four corners (any angle).
    SHEET: a held blank sheet; only its paper shows the painting, so fingers stay on top.
    WALL: a picture or frame on a wall; the whole area is replaced."""
    a = np.asarray(photo.convert("RGB")).astype(float)
    if kind == WALL:
        return _soft_quad(photo.size, corners), _wall_shade(a, corners, brightness, light)
    region = Image.new("L", photo.size, 0)
    ImageDraw.Draw(region).polygon([tuple(p) for p in corners], fill=255)
    sheet = (np.asarray(region) > 0) & paperish(a)
    return _mask_and_shade(a, sheet, region)


def save_template(name: str, label: str, photo: Image.Image, corners: list, source: str = "",
                  kind: str = SHEET, brightness: float = WALL_DEFAULTS["brightness"],
                  light: float = WALL_DEFAULTS["light"], recolor_sides: bool = True) -> Template:
    """Write a new (or re-cornered) template. `photo` should come from load_photo()."""
    d = TEMPLATES / name
    d.mkdir(parents=True, exist_ok=True)
    mask, shade = analyse(photo, corners, kind, brightness, light)
    photo.convert("RGB").save(d / "photo.png")
    mask.save(d / "mask.png")
    shade.save(d / "shade.png")
    corners = [[round(float(x), 1), round(float(y), 1)] for x, y in corners]
    meta = {"label": label, "corners": corners, "kind": kind}
    sides = canvas_sides(photo, corners) if kind == WALL and recolor_sides else None
    save_sides(d, sides)
    if kind == WALL:
        meta.update(brightness=round(float(brightness), 3), light=round(float(light), 3),
                    recolor_sides=bool(recolor_sides))
        if sides:
            meta["sides_old"] = sides["old"]
    if source:
        meta["source"] = source
    (d / "template.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return template(name)


def template_settings(t: "Template") -> dict:
    """kind / brightness / light as saved (older templates are all held sheets)."""
    m = json.loads((t.dir / "template.json").read_text(encoding="utf-8"))
    return {"kind": m.get("kind", SHEET), "brightness": m.get("brightness", WALL_DEFAULTS["brightness"]),
            "light": m.get("light", WALL_DEFAULTS["light"]), "source": m.get("source", ""),
            "recolor_sides": m.get("recolor_sides", True)}


def delete_template(name: str) -> None:
    shutil.rmtree(TEMPLATES / name)


def rebuild(t: Template) -> None:
    """Redo mask and shade from photo.png (after editing the photo)."""
    photo = Image.open(t.dir / "photo.png").convert("RGB")
    if not t.rect:
        opts = template_settings(t)
        save_template(t.name, t.label, photo, t.corners, opts["source"], opts["kind"], opts["brightness"],
                      opts["light"], opts["recolor_sides"])
        return
    # The original studio templates: the sheet is found automatically (front-on rectangle).
    a = np.asarray(photo).astype(float)
    x0, y0, w, h = find_sheet(whiteish(a))
    x0, y0, w, h, paper = grow_sheet(a, x0, y0, w, h)
    inrect = np.zeros(paper.shape, bool)
    inrect[y0:y0 + h, x0:x0 + w] = True
    region = Image.new("L", photo.size, 0)
    region.paste(255, (x0, y0, x0 + w, y0 + h))
    mask, shade = _mask_and_shade(a, inrect & paper, region)
    mask.save(t.dir / "mask.png")
    shade.save(t.dir / "shade.png")
    meta = json.loads((t.dir / "template.json").read_text(encoding="utf-8"))
    meta.update(rect=[x0, y0, w, h], corners=[[x0, y0], [x0 + w, y0], [x0 + w, y0 + h], [x0, y0 + h]])
    (t.dir / "template.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    print(f"{t.name}: sheet at x={x0} y={y0} {w}x{h} (ratio {w / h:.3f})")


# --------------------------------------------------------------------------- room templates (true size)
#
# A photo of a room with an EMPTY wall. template.json holds:
#   corners  the free wall area where art may hang (TL, TR, BR, BL; a real rectangle on the wall)
#   measure  {"p1": [x, y], "p2": [x, y], "inches": 80}: a line on something flush with the wall (a door)
#   hang     [x, y]: where the bottom centre of a painting goes (big pieces grow upward from it)
#   light, brightness (None = from the wall), depth (canvas depth, inches)
# The painting is drawn at its real size (from its description), with its canvas sides in perspective, a
# drop shadow away from the room's light and a contact shadow where it meets the wall.

ROOM = "room"
ROOM_DEFAULTS = {"light": 0.5, "brightness": None, "depth": 1.5}
ROOM_TAG = "room-photo"                    # uploaded as SLUG-room-photo--TEMPLATE.jpg
SIZE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*[\"”″']?\s*[x×]\s*(\d+(?:\.\d+)?)", re.I)
UNIT = [(0, 0), (1, 0), (1, 1), (0, 1)]


class TooBig(ValueError):
    pass


def painting_size(p: dict) -> tuple[float, float] | None:
    """The painting's size in inches from its description ("16 × 20″"), as (a, b) in the order written."""
    m = SIZE_RE.search(p.get("description") or "")
    return (float(m.group(1)), float(m.group(2))) if m else None


def oriented(size: tuple[float, float] | None, art: Image.Image) -> tuple[float, float]:
    """(width, height) in inches, the long side along the photo's long side; 16 × 20 if unknown."""
    a, b = sorted(size or (16.0, 20.0))
    return (b, a) if art.width > art.height else (a, b)


def _ap(c, x, y):
    a, b, cc, d, e, f, g, h = c
    den = g * x + h * y + 1
    return (a * x + b * y + cc) / den, (d * x + e * y + f) / den


def room_frame(meta: dict) -> dict:
    """The wall's coordinates in inches: size of the free area, inches→photo and photo→inches maps."""
    C = [tuple(p) for p in meta["corners"]]
    fwd, inv = coeffs(UNIT, C), coeffs(C, UNIT)       # unit square → photo, photo → unit square
    qw, qh = quad_size(C)
    asp = qh / max(qw, 1e-6)
    m = meta["measure"]
    u1, u2 = _ap(inv, *m["p1"]), _ap(inv, *m["p2"])
    span = float(np.hypot(u2[0] - u1[0], asp * (u2[1] - u1[1])))
    W = float(m["inches"]) / max(span, 1e-6)
    H = asp * W
    hu = _ap(inv, *meta["hang"])
    return {"W": W, "H": H, "ppi": qw / W, "hang": (hu[0] * W, hu[1] * H),
            "to_img": lambda x, y: _ap(fwd, x / W, y / H), "to_wall": lambda x, y: (lambda u: (u[0] * W, u[1] * H))(_ap(inv, x, y))}


def _wall_light(a: np.ndarray, corners: list) -> np.ndarray:
    """The wall's brightness, smoothed (the free area is bare wall, so it's the room's light itself)."""
    region = (np.asarray(_soft_quad((a.shape[1], a.shape[0]), corners, 1)) > 0).astype(float)
    w, h = quad_size(corners)
    r = max(12, round(min(w, h) / 8))
    lum = a.mean(-1)
    num, den = smooth(lum * region, r=r), smooth(region, r=r)
    return np.where(den > 1e-6, num / np.maximum(den, 1e-6), np.nan)


def _sample(field: np.ndarray, x: float, y: float) -> float:
    H, W = field.shape
    v = field[int(np.clip(y, 0, H - 1)), int(np.clip(x, 0, W - 1))]
    return float(v) if np.isfinite(v) else float(np.nanmean(field))


def placement(meta: dict, size_in: tuple[float, float]) -> tuple[float, float, float, float]:
    """Where the painting hangs, in wall inches (x0, y0, w, h): bottom centre on the hang point, kept inside
    the free area. Raises TooBig if it doesn't fit."""
    fr = room_frame(meta)
    w, h = size_in
    if w > fr["W"] + 0.01 or h > fr["H"] + 0.01:
        raise TooBig(f"A {w:g} × {h:g}″ painting is too big for this wall ({fr['W']:.0f} × {fr['H']:.0f}″ free).")
    hx, hy = fr["hang"]
    x0 = float(np.clip(hx - w / 2, 0, fr["W"] - w))
    y0 = float(np.clip(hy - h, 0, fr["H"] - h))
    return x0, y0, w, h


def render_room(art: Image.Image, photo: Image.Image, meta: dict, size_in: tuple[float, float]) -> Image.Image:
    art, photo = art.convert("RGB"), photo.convert("RGB")
    fr = room_frame(meta)
    x0, y0, w, h = placement(meta, size_in)
    depth = float(meta.get("depth") or ROOM_DEFAULTS["depth"])
    light = float(meta.get("light", ROOM_DEFAULTS["light"]))
    a = np.asarray(photo).astype(float)
    Wp, Hp = photo.size

    B = [fr["to_img"](x, y) for x, y in ((x0, y0), (x0 + w, y0), (x0 + w, y0 + h), (x0, y0 + h))]  # on the wall
    ppi = float(np.hypot(B[1][0] - B[0][0], B[1][1] - B[0][1])) / w
    c = (Wp / 2, Hp / 2)                      # camera straight ahead of the photo's centre
    Z = 1.2 * Wp / ppi                        # camera distance (inches), for a normal ~45° lens
    k = Z / (Z - depth)
    F = [(c[0] + (x - c[0]) * k, c[1] + (y - c[1]) * k) for x, y in B]  # the canvas front, `depth` off the wall

    field = _wall_light(a, meta["corners"])
    wall_mean = float(np.nanmean(field))
    bright = meta.get("brightness")
    bright = float(bright) if bright else float(np.clip(0.45 + 0.6 * wall_mean / 255, 0.55, 1.0))   # dim room, dimmer art

    # --- shadows on the wall: away from the light (brighter side of the wall), a little downward
    cx, cy = np.mean([p[0] for p in B]), np.mean([p[1] for p in B])
    span = max(abs(B[1][0] - B[0][0]), 20)
    fl, fr_, ft, fb = (_sample(field, cx - span, cy), _sample(field, cx + span, cy),
                       _sample(field, cx, cy - span), _sample(field, cx, cy + span))
    lx, ly = (fr_ - fl) / max(fr_ + fl, 1), (fb - ft) / max(fb + ft, 1)    # towards the light
    dvec = np.array([-lx, -ly])
    n = float(np.hypot(*dvec))
    dvec = dvec / n if n > 0.02 else np.array([0.0, 1.0])
    off = dvec * depth * ppi * 0.45 + np.array([0.0, depth * ppi * 0.45])
    shadow = Image.new("L", photo.size, 0)
    ImageDraw.Draw(shadow).polygon([(x + off[0], y + off[1]) for x, y in F], fill=255)
    shadow = np.asarray(shadow.filter(ImageFilter.GaussianBlur(depth * ppi * 0.5 + 2))).astype(float) / 255
    contact = Image.new("L", photo.size, 0)
    ImageDraw.Draw(contact).polygon([(x, y + ppi * 0.1) for x, y in B], fill=255)
    contact = np.asarray(contact.filter(ImageFilter.GaussianBlur(ppi * 0.15 + 1))).astype(float) / 255
    dark = np.maximum(0.7 * shadow, 0.5 * contact)
    out = a * (1 - dark[..., None])

    # --- the painting, at the size it will be on screen
    fw, fh = (max(8, round(v)) for v in quad_size(F))
    flat = np.asarray(cover(art, fw, fh)).astype(float)
    rel = np.nan_to_num(field / max(_sample(field, cx, cy), 1e-3), nan=1.0)
    shade = np.clip(bright * (1 + light * (rel - 1)), 0.35, 1.3)
    flat_img = Image.fromarray(np.clip(flat, 0, 255).astype(np.uint8))

    def paste(src: Image.Image, src_pts, dst_pts, dim: float):
        nonlocal out
        warped = np.asarray(src.transform(photo.size, Image.PERSPECTIVE, coeffs(dst_pts, src_pts), Image.BICUBIC)
                            ).astype(float)
        m = np.asarray(_soft_quad(photo.size, dst_pts)).astype(float)[..., None] / 255
        out = out * (1 - m) + warped * shade[..., None] * dim * m

    # canvas sides: the painting wraps round (mirror of its edge), darker than the front; the hidden ones end
    # up under the front, so all four are drawn first
    t = max(2, round(depth / w * fw))
    tv = max(2, round(depth / h * fh))
    sides = [
        ((0, 0, fw, tv), [(0, 0), (fw, 0), (fw, tv), (0, tv)], [F[0], F[1], B[1], B[0]]),
        ((fw - t, 0, fw, fh), [(t, 0), (t, fh), (0, fh), (0, 0)], [F[1], F[2], B[2], B[1]]),
        ((0, fh - tv, fw, fh), [(fw, tv), (0, tv), (0, 0), (fw, 0)], [F[2], F[3], B[3], B[2]]),
        ((0, 0, t, fh), [(0, fh), (0, 0), (t, 0), (t, fh)], [F[3], F[0], B[0], B[3]]),
    ]
    for box, sp, dp in sides:
        paste(flat_img.crop(box), sp, dp, 0.55)
    paste(flat_img, [(0, 0), (fw, 0), (fw, fh), (0, fh)], F, 1.0)
    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8))


def save_room_template(name: str, label: str, photo: Image.Image, meta: dict, source: str = "") -> "Template":
    d = TEMPLATES / name
    d.mkdir(parents=True, exist_ok=True)
    photo.convert("RGB").save(d / "photo.png")
    r1 = lambda p: [round(float(p[0]), 1), round(float(p[1]), 1)]  # noqa: E731
    out = {"label": label, "kind": ROOM, "corners": [r1(p) for p in meta["corners"]],
           "measure": {"p1": r1(meta["measure"]["p1"]), "p2": r1(meta["measure"]["p2"]),
                       "inches": float(meta["measure"]["inches"])},
           "hang": r1(meta["hang"]), "light": round(float(meta.get("light", ROOM_DEFAULTS["light"])), 3),
           "brightness": (round(float(meta["brightness"]), 3) if meta.get("brightness") else None),
           "depth": float(meta.get("depth") or ROOM_DEFAULTS["depth"])}
    if source:
        out["source"] = source
    (d / "template.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    return template(name)


def room_meta(t: "Template") -> dict:
    return json.loads((t.dir / "template.json").read_text(encoding="utf-8"))


# --------------------------------------------------------------------------- making one

def coeffs(dst, src):
    """Perspective coefficients for Image.transform: output point dst[i] samples input point src[i]."""
    a, b = [], []
    for (x, y), (X, Y) in zip(dst, src):
        a += [[x, y, 1, 0, 0, 0, -X * x, -X * y], [0, 0, 0, x, y, 1, -Y * x, -Y * y]]
        b += [X, Y]
    return np.linalg.solve(np.array(a, float), np.array(b, float))


def cover(art: Image.Image, w: int, h: int) -> Image.Image:
    """The painting scaled to cover w×h, centre-cropped where its shape differs from the sheet's."""
    s = max(w / art.width, h / art.height)
    rw, rh = max(w, round(art.width * s)), max(h, round(art.height * s))
    cx, cy = (rw - w) // 2, (rh - h) // 2
    return art.resize((rw, rh), Image.LANCZOS).crop((cx, cy, cx + w, cy + h))


def make(art: Image.Image, tpl: Template | str | None = None,
         size_in: tuple[float, float] | None = None) -> Image.Image:
    """The painting on the sheet. `tpl`: a Template, a template name, or None for the default that fits.
    `size_in`: the painting's real size in inches (room templates; any order, see oriented())."""
    art = art.convert("RGB")
    t = tpl if isinstance(tpl, Template) else template(tpl) if tpl else default_for(art)
    meta = json.loads((t.dir / "template.json").read_text(encoding="utf-8"))
    if t.kind == ROOM:
        return render_room(art, Image.open(t.dir / "photo.png"), meta, oriented(size_in, art))
    return render(art, Image.open(t.dir / "photo.png"), Image.open(t.dir / "mask.png"),
                  Image.open(t.dir / "shade.png"), t.corners, t.rect, load_sides(t.dir, meta))


def render(art: Image.Image, photo: Image.Image, mask: Image.Image, shade_img: Image.Image, corners: list,
           rect: list | None = None, sides: dict | None = None) -> Image.Image:
    """make() without the template files (the template editor previews unsaved corners with this)."""
    art, photo, mask = art.convert("RGB"), photo.convert("RGB"), mask.convert("L")
    shade = np.asarray(shade_img.convert("L")).astype(float) / 200.0
    painted = np.asarray(photo).astype(float).copy()

    if rect:     # front-on sheet: paste straight in (exactly as these templates have always been made)
        x0, y0, w, h = rect
        a = np.asarray(cover(art, w, h)).astype(float)
        painted[y0:y0 + h, x0:x0 + w] = a * shade[y0:y0 + h, x0:x0 + w, None]
    else:        # sheet at an angle: warp the painting onto its four corners
        w, h = (max(1, round(v)) for v in quad_size(corners))
        flat = cover(art, w, h)
        warped = flat.transform(photo.size, Image.PERSPECTIVE,
                                coeffs(corners, [(0, 0), (w, 0), (w, h), (0, h)]), Image.BICUBIC)
        a = np.asarray(warped).astype(float)
        inside = np.asarray(mask) > 0
        painted[inside] = (a * shade[..., None])[inside]

    painted = Image.fromarray(np.clip(painted, 0, 255).astype(np.uint8))
    out = Image.composite(painted, photo, mask)
    if sides and not rect:   # the old picture's canvas sides/rim (outside the mask), recoloured to the new edges
        fa = np.asarray(flat).astype(float)
        e = EDGE_PX
        new = np.array([fa[:e].mean((0, 1)), fa[:, -e:].mean((0, 1)), fa[-e:].mean((0, 1)), fa[:, :e].mean((0, 1))])
        ratio = np.clip(new / np.maximum(np.array(sides["old"], float), 8.0), 0.15, 5.0)
        idx = sides["edge"].astype(int)
        on = (idx > 0) & (np.asarray(mask) < 255)
        o = np.asarray(out).astype(float)
        wgt = sides["weight"][on][:, None]
        o[on] = o[on] * (1 + wgt * (ratio[idx[on] - 1] - 1))
        out = Image.fromarray(np.clip(o, 0, 255).astype(np.uint8))
    return out


def make_for(slug: str, tpl: str | None = None) -> Path | None:
    p = product(slug)
    if not p or not p.get("images"):
        return None
    OUT.mkdir(exist_ok=True)
    out = OUT / f"{slug}-poster.jpg"
    make(fetch(p["images"][0]["url"]), tpl).save(out, "JPEG", quality=90)
    return out


def missing() -> list[str]:
    r = requests.get(STRAPI + "/api/products", timeout=60, params={
        "filters[hasPoster][$eq]": "true", "pagination[limit]": 200,
        "populate[images][fields][0]": "name", "populate[images][fields][1]": "url"})
    r.raise_for_status()
    return [p["slug"] for p in r.json()["data"] if not poster_photo(p)]


# --------------------------------------------------------------------------- publishing to Strapi

def _sd():
    sys.path.insert(0, str(HERE.parent / "describe"))
    import strapi_desc as sd  # token + Strapi URL from .env.railway
    return sd


def poster_products(all_paintings: bool = False) -> list[dict]:
    """Every poster product (or with all_paintings, every original painting), drafts too, newest first, with
    images (id, name, url), description and `live` (published). Needs STRAPI_WRITE_TOKEN."""
    sd = _sd()
    hdr = sd.headers()
    params = {"pagination[limit]": 200, "status": "draft",
              "sort[0]": "createdAt:desc", "fields[0]": "title", "fields[1]": "slug", "fields[2]": "description",
              "populate[images][fields][0]": "name", "populate[images][fields][1]": "url"}
    not_paintings: set[str] = set()
    if all_paintings:   # the token can't filter by category, so books/merch/posters come from the public API
        pubcat = requests.get(STRAPI + "/api/products", timeout=60, params={
            "pagination[limit]": 200, "fields[0]": "slug", "populate[category][fields][0]": "slug"})
        pubcat.raise_for_status()
        not_paintings = {p["slug"] for p in pubcat.json()["data"]
                         if (p.get("category") or {}).get("slug") in ("books", "merch", "posters")}
    else:
        params["filters[hasPoster][$eq]"] = "true"
    r = requests.get(sd.BASE + "/api/products", params=params, headers=hdr, timeout=60)
    r.raise_for_status()
    pub = requests.get(sd.BASE + "/api/products", headers=hdr, timeout=60, params={**params, "status": "published"})
    pub.raise_for_status()
    live = {p["documentId"] for p in pub.json()["data"]}
    rows = [p for p in r.json()["data"] if p["slug"] not in not_paintings
            and (not all_paintings or (painting_size(p)       # every painting's description gives its size
                                       and not re.search(r"poster|towel|mug|shirt|trunks|^product-|^test-", p["slug"])))]
    for p in rows:
        p["live"] = p["documentId"] in live
        p["images"] = p.get("images") or []
    return rows


def small_print_list() -> list[dict]:
    """Every original painting (drafts too) with its hasSmallPrint tick, A to Z."""
    sd = _sd()
    hdr = sd.headers()
    params = {"pagination[limit]": 200, "status": "draft", "sort[0]": "title:asc", "fields[0]": "title",
              "fields[1]": "slug", "fields[2]": "description", "fields[3]": "hasSmallPrint",
              "populate[images][fields][0]": "url", "populate[images][fields][1]": "formats"}
    r = requests.get(sd.BASE + "/api/products", params=params, headers=hdr, timeout=60)
    if r.status_code == 400 and "hasSmallPrint" in r.text:
        raise RuntimeError("Strapi doesn't have the hasSmallPrint field yet (Railway still deploying?).")
    r.raise_for_status()
    pub = requests.get(sd.BASE + "/api/products", headers=hdr, timeout=60, params={**params, "status": "published"})
    pub.raise_for_status()
    live = {p["documentId"] for p in pub.json()["data"]}
    rows = [p for p in r.json()["data"] if painting_size(p)
            and not re.search(r"poster|towel|mug|shirt|trunks|^product-|^test-", p["slug"])]
    for p in rows:
        p["live"] = p["documentId"] in live
        p["hasSmallPrint"] = bool(p.get("hasSmallPrint"))
        first = (p.get("images") or [None])[0] or {}
        p["thumb"] = ((first.get("formats") or {}).get("thumbnail") or {}).get("url") or first.get("url")
    return rows


def set_small_print(p: dict, on: bool) -> None:
    """Tick or untick hasSmallPrint; a published product is published again so the site sees it."""
    sd = _sd()
    q = {"status": "published"} if p.get("live") else {}
    u = requests.put(f"{sd.BASE}/api/products/{p['documentId']}", params=q, headers=sd.headers(), timeout=60,
                     json={"data": {"hasSmallPrint": on}})
    if not u.ok:
        raise RuntimeError(f"{p['slug']}: update failed {u.status_code}: {u.text[:300]}")
    p["hasSmallPrint"] = on


def studio_photos(p: dict) -> list[str]:
    """Names of the templates behind this product's studio photos ("legacy" for the older ones)."""
    return [n for n in (template_of(i["name"]) for i in p["images"][1:]) if n and not n.startswith(SMALL_PREFIX)]


def add_studio_photo(p: dict, t: Template, art: Image.Image | None = None, replace_printful: bool = False,
                     image: Image.Image | None = None) -> str:
    """Upload a studio photo made with template `t` and add it after the product's other photos. Only a photo
    from this same template is replaced; everything else stays. `art`: the painting (default: the product's
    first photo); `image`: an already-made result, to skip making it again. Returns what was done."""
    sd = _sd()
    hdr = sd.headers()
    imgs = p["images"]
    if not imgs:
        raise RuntimeError(f"{p['slug']} has no photos in Strapi yet; add the painting photo first.")
    if image is None:
        image = make(art if art is not None else fetch(imgs[0]["url"]), t, painting_size(p))
    keep = [imgs[0]] + [i for i in imgs[1:] if not made_by(i["name"], t)
                        and not (replace_printful and "poster" in i["name"].lower() and not template_of(i["name"]))]
    dropped = [i["name"] for i in imgs if i not in keep]
    buf = io.BytesIO()
    image.convert("RGB").save(buf, "JPEG", quality=90)
    name = (p.get("title") or p["slug"]).replace(" - Original Art", "").strip()
    up = requests.post(sd.BASE + "/api/upload", headers=hdr, timeout=180,
                       files={"files": (upload_name(p["slug"], t), buf.getvalue(), "image/jpeg")},
                       data={"fileInfo": json.dumps({"alternativeText":
                             f"{name}, hanging on a wall at its real size" if t.kind == ROOM
                             else f"{name} 8×10 print, held up in an art studio" if is_small(t)
                             else f"{name} poster print, held up in an art studio"})})
    if not up.ok:
        raise RuntimeError(f"Upload failed {up.status_code}: {up.text[:300]}")
    new = up.json()[0]
    q = {"status": "published"} if p.get("live") else {}
    u = requests.put(f"{sd.BASE}/api/products/{p['documentId']}", params=q, headers=hdr, timeout=60,
                     json={"data": {"images": [i["id"] for i in keep] + [new["id"]]}})
    if not u.ok:
        raise RuntimeError(f"Product update failed {u.status_code}: {u.text[:300]}")
    p["images"] = keep + [{"id": new["id"], "name": new.get("name", upload_name(p["slug"], t)), "url": new.get("url", "")}]
    return f"{p['slug']}: +{t.name} photo" + (f", removed {', '.join(dropped)}" if dropped else "")


def publish(slugs: list[str], replace_printful: bool, dry: bool, redo: bool = False,
            tpl: str | None = None, rotate: bool = False) -> None:
    """Add a studio photo to each poster product in Strapi (after its other photos). Products that already
    have one are skipped unless `redo`. Needs STRAPI_WRITE_TOKEN with Upload > upload, plus Product find/update."""
    turn = 0
    for p in poster_products():
        if slugs and p["slug"] not in slugs:
            continue
        if not p["images"] or (not redo and studio_photos(p)):
            continue
        art = fetch(p["images"][0]["url"])
        if tpl:
            t = template(tpl)
        elif rotate:
            fits = fitting(art)
            t, turn = fits[turn % len(fits)], turn + 1
        else:
            t = default_for(art)
        if dry:
            old = [i["name"] for i in p["images"][1:] if made_by(i["name"], t)
                   or (replace_printful and "poster" in i["name"].lower() and not template_of(i["name"]))]
            print(f"{p['slug']}: +{t.name} photo" + (f", removing {', '.join(old)}" if old else ""))
            continue
        try:
            print(add_studio_photo(p, t, art, replace_printful))
        except RuntimeError as e:
            sys.exit(str(e))


def main() -> None:
    a = sys.argv[1:]
    flags = {x for x in a[1:] if x.startswith("--")}
    tpl = None
    if "--template" in a:
        i = a.index("--template")
        tpl = a[i + 1] if i + 1 < len(a) else sys.exit("--template needs a name")
        template(tpl)  # fail early on a typo
        a = a[:i] + a[i + 2:]
    words = [x for x in a[1:] if not x.startswith("--")]
    if a[:1] == ["publish"]:
        publish(words, "--replace-printful" in flags, dry="--go" not in flags, redo="--redo" in flags,
                tpl=tpl, rotate="--rotate" in flags)
        if "--go" not in flags:
            print("\nDry run. Add --go to upload.")
    elif a[:1] == ["build"]:
        for t in templates():
            if not words or t.name in words:
                rebuild(t)
    elif a[:1] == ["templates"]:
        for t in templates():
            w, h = t.size
            print(f"{t.name:24} {t.orientation:9} {round(w)}x{round(h)}  {t.label}")
    elif a[:1] == ["make"] and words:
        for slug in words:
            print(slug, "->", make_for(slug, tpl) or "no product/photo")
    elif a[:1] == ["missing"]:
        print("\n".join(missing()))
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
