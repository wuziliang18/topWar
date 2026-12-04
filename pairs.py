"""Find two identical things standing on grass (troops or buildings) without prior templates."""
import cv2, numpy as np


def grass_mask(img):
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    return ((hsv[:, :, 0] > 30) & (hsv[:, :, 0] < 60) & (hsv[:, :, 1] > 100) & (hsv[:, :, 2] > 90)).astype(np.uint8)


def bare_mask(img):
    """Sand or sea: a drag that starts there pans the map instead of moving a unit."""
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    hue, sat, val = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]
    sand = (hue >= 12) & (hue <= 30) & (sat < 150) & (val > 170)
    sea = (hue >= 80) & (hue <= 110) & (sat > 60)
    return (sand | sea).astype(np.uint8)


def find_pairs(img, ok_point, patch=30, stride=12, thr=0.88, search=260, ring_min=0.3):
    g = grass_mask(img)
    bare = bare_mask(img)
    ring = cv2.blur(g.astype(np.float32), (90, 90))      # how much grass around a point
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    H, W = g.shape
    h = patch // 2
    cands = []
    for y in range(h + 70, H - h, stride):
        for x in range(h, W - h, stride):
            if not ok_point(x, y) or ring[y, x] < ring_min:
                continue
            p = g[y - h:y + h, x - h:x + h]
            if p.mean() > 0.3 or bare[y - h:y + h, x - h:x + h].mean() > 0.5:
                continue
            sd = gray[y - h:y + h, x - h:x + h].std()
            if sd > 28:
                cands.append((sd, x, y))
    cands.sort(reverse=True)
    pairs = []
    for sd, x, y in cands[:500]:
        t = img[y - h:y + h, x - h:x + h]
        x0, y0 = max(0, x - search), max(0, y - search)
        x1, y1 = min(W, x + search), min(H, y + search)
        r = cv2.matchTemplate(img[y0:y1, x0:x1], t, cv2.TM_CCOEFF_NORMED)
        cx, cy = x - x0 - h, y - y0 - h
        r[max(0, cy - 26):cy + 27, max(0, cx - 26):cx + 27] = -1   # ignore itself
        _, mx, _, loc = cv2.minMaxLoc(r)
        if mx >= thr:
            bx, by = loc[0] + x0 + h, loc[1] + y0 + h
            if ok_point(bx, by) and ring[by, bx] >= ring_min and bare[by - h:by + h, bx - h:bx + h].mean() <= 0.5:
                pairs.append((mx, (x, y), (bx, by)))
    pairs.sort(reverse=True)
    return pairs
