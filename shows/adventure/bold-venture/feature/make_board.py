"""Bold Venture: cut the roped panel out of Walter's skin.png (his original is not changed).
- keep only the roped area, 4 px transparent margin outside the rope
- Featured Episode: remove the episode name (+ swash) and the player; the episode picture's window becomes transparent
- remove the red arrow box from each of the three cards
"""
import sys
import numpy as np, cv2
from PIL import Image, ImageDraw

src, out = sys.argv[1], sys.argv[2]
rgb = np.asarray(Image.open(src).convert('RGB')).copy()
H, W, _ = rgb.shape
alpha = np.full((H, W), 255, np.uint8)
rng = np.random.default_rng(7)

def residual_tiles(regions, size=16, sigma=6):
    """High-frequency texture (image minus its blur) from clean areas, as tiles."""
    tiles = []
    blur = cv2.GaussianBlur(rgb.astype(np.float32), (0, 0), sigma)
    res = rgb.astype(np.float32) - blur
    for x0, y0, x1, y1 in regions:
        for y in range(y0, y1 - size + 1, 4):
            for x in range(x0, x1 - size + 1, 6):
                tiles.append(res[y:y + size, x:x + size])
    return tiles

def textured_fill(mask, tiles, size=16, valid=None, amp=0.7, edge=1.5, spread=14):
    """Fill the mask: the panel's own colour, spread in from the unmasked pixels around and between
    the marks (normalized blur), plus a light quilted grain so it isn't a smooth smear."""
    v = (mask == 0).astype(np.float32) if valid is None else valid.astype(np.float32)
    img = rgb.astype(np.float32)
    num = cv2.GaussianBlur(img * v[..., None], (0, 0), spread)
    den = cv2.GaussianBlur(v, (0, 0), spread)[..., None]
    base = num / np.maximum(den, 1e-4)
    tex = np.zeros_like(base); wsum = np.zeros(mask.shape, np.float32)
    win = np.outer(np.hanning(size), np.hanning(size)).astype(np.float32) + 1e-3
    ys, xs = np.nonzero(mask)
    for y in range(ys.min() - size // 2, ys.max() + 1, size // 2):
        for x in range(xs.min() - size // 2, xs.max() + 1, size // 2):
            t = tiles[rng.integers(len(tiles))]
            y0, x0 = max(y, 0), max(x, 0); y1, x1 = min(y + size, H), min(x + size, W)
            tex[y0:y1, x0:x1] += t[y0 - y:y1 - y, x0 - x:x1 - x] * win[y0 - y:y1 - y, x0 - x:x1 - x, None]
            wsum[y0:y1, x0:x1] += win[y0 - y:y1 - y, x0 - x:x1 - x]
    tex /= np.maximum(wsum, 1e-3)[..., None]
    soft = cv2.GaussianBlur(mask.astype(np.float32) / 255, (0, 0), edge)[..., None]
    filled = np.clip(base + amp * tex, 0, 255)
    return (filled * soft + img * (1 - soft)).astype(np.uint8)

# ---- 1. Featured Episode: episode name, its swash and the player ----
x0, y0, x1, y1 = 470, 768, 772, 940
mask = np.zeros((H, W), np.uint8)
cv2.rectangle(mask, (x0, y0), (x1, y1), 255, -1)
# Which pixels in and around the block are plain panel (not lettering, swash, player or their shadows)
f = rgb.astype(int); R, G, B = f[..., 0], f[..., 1], f[..., 2]
lum = f.mean(-1)
marks = ((lum > 115) & (R > 100)) | ((R - G > 40) & (R > 110)) | (lum < 38)
marks = cv2.dilate(marks.astype(np.uint8), np.ones((9, 9), np.uint8)).astype(bool)
valid = np.zeros((H, W), bool); valid[y0 - 30:y1 + 14, x0 - 4:x1 + 4] = True
valid &= ~marks
teal = residual_tiles([(470, 750, 770, 768)])
rgb = textured_fill(mask, teal, valid=valid, amp=0.6)

# ---- 2. The red arrow boxes: mirror the picture in from the left and from above, blend ----
boxes = [  # x0, y0, x1, y1 (inclusive) of the box, and its corner rivet (kept)
    (989, 910, 1039, 952, (1033, 949)),
    (1243, 909, 1294, 952, (1289, 950)),
    (1517, 910, 1568, 952, (1565, 950)),
]
orig = rgb.copy()
for bx0, by0, bx1, by1, (rx, ry) in boxes:
    # Texture-aware inpainting (OpenCV xphoto FSR) continues the map, desk and script into the gap.
    X0, Y0, X1, Y1 = bx0 - 70, by0 - 70, bx1 + 8, by1 + 6
    crop = cv2.cvtColor(rgb[Y0:Y1, X0:X1], cv2.COLOR_RGB2BGR)
    known = np.full(crop.shape[:2], 255, np.uint8)          # xphoto: 0 = to fill
    # The card's gold edge (right and below the box) is left out of the fill so it can't streak in,
    # then put back as it was.
    known[by0 - 2 - Y0:, bx0 - 2 - X0:] = 0
    dst = np.zeros_like(crop)
    cv2.xphoto.inpaint(crop, known, dst, cv2.xphoto.INPAINT_FSR_BEST)
    filled = cv2.cvtColor(dst, cv2.COLOR_BGR2RGB)
    box = np.zeros(crop.shape[:2], bool)
    box[by0 - 2 - Y0:by1 + 1 - Y0, bx0 - 2 - X0:bx1 + 1 - X0] = True
    region = rgb[Y0:Y1, X0:X1]
    region[box] = filled[box]
    # the gold rivet in the card frame's corner stays
    yy, xx = np.mgrid[-4:5, -4:5]
    keep = (xx ** 2 + yy ** 2) <= 9
    patch = rgb[ry - 4:ry + 5, rx - 4:rx + 5]
    patch[keep] = orig[ry - 4:ry + 5, rx - 4:rx + 5][keep]

# ---- 3. Featured episode picture window: transparent (inside the gold frame), antialiased ----
S = 4
big = Image.new('L', (W * S, H * S), 0)
ImageDraw.Draw(big).rounded_rectangle([28.6 * S, 688.6 * S, 458.4 * S, 955.4 * S], radius=9 * S, fill=255)
win = np.asarray(big.resize((W, H), Image.LANCZOS))
alpha = np.minimum(alpha, 255 - win)

# ---- 4. Outside the rope: transparent; crop to the rope with a 4 px margin ----
a = rgb.astype(int); R, G, B = a[..., 0], a[..., 1], a[..., 2]
rope = (R > 120) & (G > 80) & (B < 140) & (R - B > 55) & (R >= G)
def first_run(x, lo, hi):
    col = rope[lo:hi, x]
    for y in range(0, hi - lo - 4):
        if col[y:y + 5].sum() >= 4:
            return lo + y
    return None
# The rope's top edge is nearly straight: find it where the water behind it makes it easy,
# then look for it only within a few pixels of that line everywhere else.
ref = int(np.median([v for v in (first_run(x, 640, 700) for x in range(900, 1500, 3)) if v]))
top = np.array([first_run(x, ref - 4, ref + 8) or ref for x in range(W)])
top = np.array([int(np.median(top[max(0, x - 10):x + 11])) for x in range(W)])
yy = np.arange(H)[:, None]
outside = yy < top[None, :]
alpha[outside] = 0
crop_top = int(top.min())
img = np.dstack([rgb, alpha])[crop_top:].copy()
# Where the rope curves at the corners, the art behind it (teal, dark) shows outside: clear any
# such pixel that connects to the outer edge, within a thin band, so the rope itself is untouched.
h, w = img.shape[:2]
c = img[..., :3].astype(int); R, G, B = c[..., 0], c[..., 1], c[..., 2]
behind = ((B > R) | (G > R + 5) | (c.mean(-1) < 40)) & (img[..., 3] > 0)
band = np.zeros((h, w), bool); band[:, :16] = band[:, -16:] = True; band[-16:, :] = True; band[:22, :] = True
cand = (behind & band).astype(np.uint8)
seed = np.zeros((h, w), np.uint8)
seed[:, 0] = seed[:, -1] = seed[-1, :] = 1
seed[0, :] = 1
seed &= cand
n, lab = cv2.connectedComponents(cand, connectivity=4)
edge_labels = set(np.unique(lab[seed.astype(bool)])) - {0}
clear = np.isin(lab, list(edge_labels))
img[..., 3][clear] = 0
img[..., 3][(img[..., 3] == 0)] = 0

canvas = np.zeros((img.shape[0] + 8, W + 8, 4), np.uint8)
canvas[4:-4, 4:-4] = img
Image.fromarray(canvas, 'RGBA').save(out, optimize=False)
print('saved', canvas.shape, 'rope ref', ref, 'top range', top.min(), top.max())
