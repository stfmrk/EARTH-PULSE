"""Synthetic satellite pictures for exercises (mode=sim). Every image is stamped SIMULATION.

They mimic how each product looks (true colour, SWIR, radar) and change with the exercise:
flood widens the water, fire leaves a burn scar with active fire, an industrial accident adds a smoke plume.
"""
import io

import numpy as np
from PIL import Image, ImageDraw, ImageFont

N = 512


def _smooth(rng, cells, n=N):
    small = (rng.random((cells, cells)) * 255).astype(np.uint8)
    return np.asarray(Image.fromarray(small).resize((n, n), Image.BICUBIC), dtype=np.float32) / 255.0


def _noise(rng, octaves=((6, .5), (16, .3), (48, .2))):
    return sum(w * _smooth(rng, c) for c, w in octaves)


def _font(size):
    for f in ("DejaVuSans-Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "Arial Bold.ttf", "arialbd.ttf"):
        try:
            return ImageFont.truetype(f, size)
        except OSError:
            continue
    return ImageFont.load_default()


def render(site: dict, product: str, flood=0.0, fire=0.0, smoke=0.0, cloud=0) -> bytes:
    seed = int("".join(ch for ch in site["id"] if ch.isdigit()) or 1)
    rng = np.random.default_rng(seed)
    y, x = np.mgrid[0:N, 0:N].astype(np.float32)
    terrain = _noise(rng)
    fields = _smooth(rng, 22)
    fields = np.floor(fields * 5) / 5                                     # patchwork of parcels
    # water: a reservoir for dam / hydro / port sites, a meandering river elsewhere
    wobble = (_noise(rng, ((10, 1.0),)) - 0.5)
    if site["sector"] in ("water", "hydro", "port"):
        r = np.sqrt(((x - 256) / 150) ** 2 + ((y - 250) / 85) ** 2) + 0.35 * wobble
        water = r < 1.0 + 0.75 * flood
    else:
        path = 256 + 70 * np.sin(x / 85 + seed) + 25 * np.sin(x / 31 + seed * 2)
        water = np.abs(y - path) + 18 * wobble < 5 + 70 * flood
    # town around the site
    town = (np.sqrt((x - 290) ** 2 + (y - 300) ** 2) + 60 * wobble < 62) & ~water
    # burn scar and active fire front
    scar_r = np.sqrt((x - 230) ** 2 + (y - 210) ** 2) + 90 * (_noise(rng, ((7, 1.0),)) - 0.5)
    burn = (scar_r < 40 + 130 * fire) & ~water if fire > 0 else np.zeros_like(water)
    front = burn & (scar_r > 40 + 130 * fire - 9) & (rng.random((N, N)) < 0.35)

    if product == "s1_vv":
        v = 0.42 + 0.18 * terrain + 0.08 * fields
        v = np.where(town, 0.88, v)
        v = np.where(burn, v * 0.8, v)
        v = np.where(water, 0.05, v)
        v = np.clip(v * rng.gamma(4.0, 0.25, (N, N)), 0, 1)               # radar speckle
        rgb = np.stack([v, v, v], -1)
    else:
        swir = product == "s2_swir"
        veg = np.array([40, 160, 60] if swir else [62, 92, 46], np.float32) / 255
        soil = np.array([190, 145, 135] if swir else [150, 128, 88], np.float32) / 255
        mix = np.clip(fields * 1.1 + 0.4 * (terrain - 0.5), 0, 1)[..., None]
        rgb = veg * (1 - mix) + soil * mix
        rgb *= (0.85 + 0.3 * terrain)[..., None]
        rgb = np.where(town[..., None], np.array([175, 130, 175] if swir else [158, 154, 150], np.float32) / 255, rgb)
        rgb = np.where(water[..., None], np.array([8, 8, 24] if swir else [24, 46, 70], np.float32) / 255, rgb)
        rgb = np.where(burn[..., None], np.array([115, 40, 30] if swir else [52, 42, 36], np.float32) / 255, rgb)
        rgb = np.where(front[..., None], np.array([255, 190, 40] if swir else [230, 120, 40], np.float32) / 255, rgb)
        haze = np.zeros((N, N), np.float32)
        if fire > 0 or smoke > 0:                                          # plume drifting east-north-east
            along, across = (x - 240) * 0.92 - (y - 230) * 0.38, (x - 240) * 0.38 + (y - 230) * 0.92
            plume = np.exp(-(across / (18 + 0.25 * np.clip(along, 0, None))) ** 2) * (along > -10) * np.exp(-np.clip(along, 0, None) / 380)
            haze = np.clip(plume * (0.85 * max(fire, smoke)) * (0.7 + 0.6 * _noise(rng, ((20, 1.0),))), 0, 0.9)
            if swir:
                haze *= 0.15                                               # SWIR sees through smoke
        if cloud and not swir:
            c = _noise(rng, ((5, .6), (14, .4)))
            haze = np.maximum(haze, np.clip((c - (1 - cloud / 100)) * 4, 0, 1))
        rgb = rgb * (1 - haze[..., None]) + np.array([0.86, 0.86, 0.88]) * haze[..., None]
    img = Image.fromarray((np.clip(rgb, 0, 1) * 255).astype(np.uint8), "RGB")
    d = ImageDraw.Draw(img)
    d.rectangle([0, N - 30, N, N], fill=(20, 20, 20))
    d.text((10, N - 25), "SIMULATION · СИМУЛАЦИЯ · not real imagery", fill=(255, 214, 10), font=_font(16))
    d.line([(N - 90, 22), (N - 20, 22)], fill=(255, 255, 255), width=3)
    d.text((N - 88, 27), "2 km", fill=(255, 255, 255), font=_font(13))
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return buf.getvalue()
