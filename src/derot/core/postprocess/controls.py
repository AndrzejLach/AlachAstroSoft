"""The manual controls of every post-processing step (served to the app by /api/process/meta).

Each entry: (field, index or None, label, min, max, single step, decimals). For ``align``
each control has two parts (x and y shift).
"""

from __future__ import annotations

import copy
import math
from typing import Any

from derot.core.postprocess.finish import COLOURS

# (step, field, index or None, label, min, max, single step, decimals)
CONTROLS: dict[str, list[tuple[str, int | None, str, float, float, float, int]]] = {
    "background": [
        ("gradient", None, "Gradient removal", 0, 1, 0.05, 2),
        ("glow", None, "Glow removal", 0, 1, 0.05, 2),
        ("protect_px", None, "Edge guard (px)", 0, 40, 0.5, 1),
    ],
    "rgb_balance": [
        ("black", 0, "Red black point", 0, 0.5, 0.001, 3),
        ("black", 1, "Green black point", 0, 0.5, 0.001, 3),
        ("black", 2, "Blue black point", 0, 0.5, 0.001, 3),
        ("white", 0, "Red white point", 0.02, 1, 0.005, 3),
        ("white", 1, "Green white point", 0.02, 1, 0.005, 3),
        ("white", 2, "Blue white point", 0.02, 1, 0.005, 3),
    ],
    "align": [
        ("shifts", 0, "R shift x/y", -5, 5, 0.05, 2),
        ("shifts", 1, "B shift x/y", -5, 5, 0.05, 2),
    ],
    "denoise": [
        ("strength", None, "Strength", 0, 4, 0.1, 2),
        ("chroma", None, "Colour noise", 0, 4, 0.1, 2),
    ],
    "deconv": [
        ("sigma", None, "PSF width (px)", 0.3, 6, 0.1, 2),
        ("beta", None, "Moffat beta", 1.2, 8, 0.1, 1),
        ("psf_radius", None, "PSF radius (px)", 0, 25, 1, 0),
        ("iterations", None, "Iterations", 0, 60, 1, 0),
        ("damping", None, "Damping", 0, 0.9, 0.05, 2),
        ("tv", None, "TV regularisation", 0, 0.02, 0.0005, 4),
        ("nsr", None, "Noise (Wiener K)", 0.0005, 0.2, 0.0005, 4),
    ],
    "wavelets": [
        c
        for i in range(6)
        for c in (
            ("gains", i, f"Layer {i + 1} gain", 0, 10, 0.05, 2),
            ("thresholds", i, f"Layer {i + 1} denoise", 0, 4, 0.1, 1),
        )
    ]
    + [("edge_contrast", None, "Edge contrast", 0.01, 0.5, 0.01, 2)],
    "dering": [
        ("strength", None, "Strength", 0, 1, 0.05, 2),
        ("width_px", None, "Edge width (px)", 1, 12, 0.5, 1),
        ("edge_threshold", None, "Edge steepness", 0, 0.5, 0.01, 2),
    ],
    "levels": [
        ("black", None, "Black point", 0, 0.5, 0.001, 3),
        ("white", None, "White point", 0.05, 1, 0.005, 3),
        ("gamma", None, "Gamma", 0.3, 3, 0.05, 2),
        ("brightness", None, "Brightness", -0.5, 0.5, 0.01, 2),
        ("contrast", None, "Contrast", -0.8, 1.5, 0.02, 2),
        ("rolloff", None, "Highlight protection", 0, 1, 0.05, 2),
    ],
    "local_contrast": [
        ("strength", None, "Strength", 0, 2, 0.05, 2),
        ("radius_px", None, "Radius (px)", 1, 60, 0.5, 1),
    ],
    "color": [
        ("gains", 0, "Red", 0.3, 2.5, 0.01, 3),
        ("gains", 1, "Green", 0.3, 2.5, 0.01, 3),
        ("gains", 2, "Blue", 0.3, 2.5, 0.01, 3),
        ("saturation", None, "Saturation", 0, 2.5, 0.05, 2),
        ("hue_deg", None, "Hue (°)", -30, 30, 0.5, 1),
        ("palette_strength", None, "Palette strength", 0, 1, 0.05, 2),
    ],
    "moons": [
        ("strength", None, "Lift", 0, 1, 0.01, 2),
        ("protect_px", None, "Limb guard (px)", 1, 60, 0.5, 1),
    ],
    "finish_tone": [
        ("highlights", None, "Highlights", -1, 1, 0.01, 2),
        ("shadows", None, "Shadows", -1, 1, 0.01, 2),
        ("whites", None, "Whites", -1, 1, 0.01, 2),
        ("blacks", None, "Blacks", -1, 1, 0.01, 2),
    ],
    "finish_detail": [
        ("texture", None, "Texture", -1, 1, 0.01, 2),
        ("clarity", None, "Clarity", -1, 1, 0.01, 2),
    ],
    "finish_colour": [
        ("vibrance", None, "Vibrance", -1, 1, 0.01, 2),
        *(
            c
            for i, name in enumerate(COLOURS)
            for c in (
                ("hue", i, f"{name} hue", -45.0, 45.0, 1.0, 0),
                ("saturation", i, f"{name} saturation", -1.0, 1.0, 0.01, 2),
                ("brightness", i, f"{name} brightness", -1.0, 1.0, 0.01, 2),
            )
        ),
    ],
    "frame": [
        ("space", None, "Space around", 0, 2, 0.01, 2),
        ("offset_x", None, "Move left/right", -0.5, 0.5, 0.005, 3),
        ("offset_y", None, "Move down/up", -0.5, 0.5, 0.005, 3),
        ("rotate_deg", None, "Rotate (°)", -180, 180, 0.5, 1),
        ("scale", None, "Size (x)", 0.25, 4, 0.05, 2),
        ("sharpen", None, "Output sharpening", 0, 2, 0.05, 2),
    ],
}
TITLES = {
    "background": "Background & glow",
    "rgb_balance": "RGB balance",
    "align": "RGB alignment",
    "denoise": "Denoise",
    "deconv": "Deconvolution",
    "wavelets": "Wavelets",
    "dering": "Deringing",
    "levels": "Levels",
    "local_contrast": "Local contrast (HDR)",
    "color": "Colour",
    "moons": "Highlight moons",
    "finish_tone": "Tone & curve",
    "finish_detail": "Texture & clarity",
    "finish_colour": "Colours",
    "frame": "Frame",
}

# Text choices of a step (shown as pickers): field -> [(value, label)]
CHOICES: dict[str, dict[str, list[tuple[str, str]]]] = {
    "wavelets": {
        "channels": [("luminance", "Brightness only"), ("rgb", "Each colour channel")],
        "layers": [("b3", "Classic (B3 spline)"), ("edge", "Edge-aware (no halos)")],
    },
    "denoise": {
        "method": [("nlm", "Non-local means"), ("wavelet", "Wavelet")],
        "noise": [("photon", "Photon (evened out)"), ("uniform", "Uniform")],
    },
    "deconv": {
        "method": [
            ("rl", "Richardson-Lucy"),
            ("rltv", "Richardson-Lucy + TV"),
            ("wiener", "Wiener"),
        ],
        "psf": [
            ("auto", "Auto (moon if usable)"),
            ("gaussian", "Gaussian"),
            ("moffat", "Moffat"),
            ("moon", "Moon in the image"),
            ("file", "Star / PSF image…"),
        ],
    },
    "frame": {
        "crop": [
            ("original", "Whole picture"),
            ("1:1", "Square 1:1"),
            *((r, r) for r in ("5:4", "4:3", "3:2", "16:9", "4:5", "9:16")),
        ],
        "orient": [
            ("as_is", "As it is"),
            ("north", "North up"),
            ("axis", "Planet's axis up"),
        ],
        "flip": [
            ("none", "None"),
            ("horizontal", "Left - right"),
            ("vertical", "Top - bottom"),
        ],
    },
}
CHOICE_HINTS = {  # "<step>.<field>"
    "wavelets.channels": "Brightness only: the brightness is sharpened and the same change added "
    "to R, G and B - no colour fringes, no boosted colour noise. Each colour channel: R, G, B "
    "sharpened separately (the classic way).",
    "wavelets.layers": "Classic: B3-spline à-trous layers (RegiStax-like). Edge-aware: steep edges "
    "(limb, rings, the rings' shadow) stay out of the detail layers, so boosting them gives no "
    "halos (edge-avoiding à trous, Dammertz et al. 2010).",
    "denoise.noise": "Photon: stacked noise grows with brightness; it is evened out first "
    "(square root) so bright and dark areas are treated alike. Uniform: the noise is taken as "
    "equal everywhere.",
    "denoise.method": "Non-local means (Auto's choice): averages pixels with similar surroundings, "
    "keeps belt and ring edges. Wavelet: shrinks the finest detail layers (classic); costs a "
    "little real detail.",
    "deconv.method": "Richardson-Lucy: iterative, the standard for planets. + TV: total-variation "
    "regularised (Dey et al. 2006), less noise and ringing. Wiener: one pass, fast.",
    "deconv.psf": "The blur to undo. Moon: measured on a small moon in this image (seeing, "
    "stacking and collimation, asymmetry included). Auto uses the moon when one is usable, else "
    "a Gaussian.",
    "frame.crop": "Whole picture, or a shape with the planet (and Saturn's rings) in the middle.",
    "frame.orient": "Turns the picture by its measurement: celestial north up, or the planet's "
    "north pole up. Without a measurement nothing is turned. South up: Rotate 180.",
    "frame.flip": "Mirrors the picture, e.g. to undo a star diagonal.",
}
# A control is shown only when the step's choices match (field -> allowed values)
CONTROL_WHEN: dict[tuple[str, str], dict[str, tuple[str, ...]]] = {
    **{
        ("frame", f): {"crop": ("1:1", "5:4", "4:3", "3:2", "16:9", "4:5", "9:16")}
        for f in ("space", "offset_x", "offset_y")
    },
    ("wavelets", "edge_contrast"): {"layers": ("edge",)},
    ("deconv", "sigma"): {"psf": ("auto", "gaussian", "moffat", "moon", "file")},
    ("deconv", "beta"): {"psf": ("moffat",)},
    ("deconv", "psf_radius"): {"psf": ("auto", "moon", "file")},
    ("deconv", "iterations"): {"method": ("rl", "rltv")},
    ("deconv", "damping"): {"method": ("rl", "rltv")},
    ("deconv", "tv"): {"method": ("rltv",)},
    ("deconv", "nsr"): {"method": ("wiener",)},
}

# Tabs of the recipe panel: tools of a similar scope. The processing order stays the fixed
# step order above, whatever tab a step is shown in.
GROUPS = {
    "Clean": ("background", "denoise"),
    "Sharpen": ("deconv", "wavelets", "dering"),
    "Tone": ("levels", "local_contrast", "moons"),
    "Colour": ("rgb_balance", "align", "color"),
    "Finish": ("finish_tone", "finish_detail", "finish_colour", "frame"),
}
STEP_GROUP = {step: g for g, steps in GROUPS.items() for step in steps}

# One-line hints shown on hover: what a step does, and what a control changes.
STEP_HINTS = {
    "background": "Removes a smooth sky gradient and the glow (ghost halo) around the planet; "
    "the planet's own edge and the moons are kept.",
    "rgb_balance": "Automatic colour balance like WaveSharp's: each channel's sky becomes black "
    "and its highlights match the others, so the background is neutral.",
    "align": "Shifts red and blue onto green to remove colour fringes from atmospheric dispersion.",
    "denoise": "Smooths fine noise before sharpening, so sharpening does not amplify it.",
    "deconv": "Undoes the seeing blur (Richardson-Lucy with a Gaussian PSF).",
    "wavelets": "Sharpens detail layer by layer, from the finest (1) to the coarsest (6).",
    "dering": "Removes the bright and dark rims that sharpening leaves along steep edges: the "
    "limb, the rings, and edges on the disc such as the rings' shadow on the globe.",
    "levels": "Sets black and white points, gamma, brightness and contrast.",
    "local_contrast": "Brings out belts and zones on the planet's surface (rings and sky stay "
    "as they are).",
    "color": "White balance, saturation, hue, and the planet's colours from NASA reference images.",
    "moons": "Brightens faint moons without touching the planet.",
    "finish_tone": "Lighter or darker highlights, shadows, whites and blacks, and a curve to "
    "draw by hand. Brightness only: colours keep their balance and black stays black.",
    "finish_detail": "Texture for small features, clarity for belts and larger ones. The limb "
    "keeps its shape.",
    "finish_colour": "Vibrance, and hue, saturation and brightness of one colour at a time.",
    "frame": "Crop, turn, flip and resize, with the planet kept in the middle. The stage shows "
    "the outline; Save and Export… write the framed picture.",
}
CONTROL_HINTS = {
    "Gradient removal": "How much of the fitted sky gradient to subtract (1 = all of it).",
    "Glow removal": "How much of the glow around the planet to subtract (1 = all of it).",
    "Edge guard (px)": "Width of the band around the planet left untouched, so its soft limb "
    "is not cut.",
    "Red black point": "Red level that becomes black (the sky's red).",
    "Green black point": "Green level that becomes black (the sky's green).",
    "Blue black point": "Blue level that becomes black (the sky's blue).",
    "Red white point": "Red level of the planet's highlights; higher = less red.",
    "Green white point": "Green level of the planet's highlights; higher = less green.",
    "Blue white point": "Blue level of the planet's highlights; higher = less blue.",
    "R shift x/y": "Red channel shift in pixels (x right, y down) relative to green.",
    "B shift x/y": "Blue channel shift in pixels (x right, y down) relative to green.",
    "Strength": "How strong the effect is.",
    "Colour noise": "Smooths colour speckle (the planet's colour changes slowly) without "
    "touching the brightness detail; 0 = off.",
    "PSF width (px)": "Gaussian/Moffat: width of the blur to undo; too large gives rings and "
    "noise. With a moon PSF it only sizes the search and the fallback.",
    "Moffat beta": "Moffat wings: smaller = wider wings (seeing halo), large = close to a "
    "Gaussian.",
    "PSF radius (px)": "Size of the moon/star cut-out used as the PSF; 0 = auto from the seeing.",
    "TV regularisation": "Total-variation weight: higher keeps noise and ringing down but "
    "flattens fine texture (0.002 is a good start).",
    "Noise (Wiener K)": "Wiener noise-to-signal: higher = smoother, lower = sharper and noisier.",
    "Iterations": "More iterations sharpen more, and amplify noise more.",
    "Damping": "Holds back deconvolution in flat, noisy areas.",
    "Edge width (px)": "How far from edges the deringing works.",
    "Edge steepness": "Edges on the disc steeper than this are protected (brightness change per "
    "pixel, as a fraction of the planet's brightness). Lower = more edges protected; 0 = only "
    "the planet's outline. Belts stay sharpened at the default 0.12.",
    "Black point": "Brightness that becomes black.",
    "White point": "Brightness that becomes white.",
    "Gamma": "Above 1 brightens mid-tones, below 1 darkens them.",
    "Brightness": "Shifts all tones up or down.",
    "Contrast": "Spreads tones apart (positive) or together (negative).",
    "Highlight protection": "Eases the brightest tones toward white instead of cutting them off, "
    "so bright zones keep their detail when contrast or sharpening pushes them up; 0 = off.",
    "Radius (px)": "Size of the features to bring out: small for fine detail, large for belts.",
    "Red": "Red gain.",
    "Green": "Green gain.",
    "Blue": "Blue gain.",
    "Saturation": "Colour intensity (1 = unchanged).",
    "Hue (°)": "Rotates all colours.",
    "Palette strength": "How far colours move toward the NASA reference palette.",
    "Lift": "How much faint moons are brightened.",
    "Limb guard (px)": "Band around the planet where moons are not brightened.",
    "Edge contrast": "Edge-aware layers: brightness steps above about this fraction of the "
    "planet's brightness count as edges and are not sharpened (no halos). Lower = more edges "
    "protected.",
}
CONTROL_HINTS |= {
    "Highlights": "Bright zones: left brings their detail back, right makes them glow.",
    "Shadows": "Dark belts and the dim side of the disc: right opens them up. It also lifts the "
    "faint glow around the planet.",
    "Whites": "The very brightest tones: sets how close to white the picture goes.",
    "Blacks": "The very darkest tones: left makes them deeper.",
    "Texture": "Small features (a few pixels). Left smooths them.",
    "Clarity": "Belts, zones and storms. Left gives a softer look.",
    "Vibrance": "Strengthens pale colours more than strong ones, so nothing turns gaudy.",
    "Space around": "Empty space on each side, as a share of the planet's width.",
    "Move left/right": "Moves the planet off the middle, e.g. to make room for a moon.",
    "Move down/up": "Moves the planet off the middle, e.g. to make room for a moon.",
    "Rotate (°)": "Turns the picture clockwise.",
    "Size (x)": "Size of the written picture; 1 = the stack's own pixels.",
    "Output sharpening": "A light sharpening at the final size, on the planet only. Use it "
    "after enlarging or shrinking; seen with Show framed.",
}
for _c in COLOURS:
    CONTROL_HINTS[f"{_c} hue"] = f"Turns {_c.lower()} toward its neighbouring colours."
    CONTROL_HINTS[f"{_c} saturation"] = f"Strength of {_c.lower()}; -1 = grey."
    CONTROL_HINTS[f"{_c} brightness"] = f"Makes {_c.lower()} areas lighter or darker."

for _i in range(6):
    CONTROL_HINTS[f"Layer {_i + 1} gain"] = (
        f"Sharpening of detail layer {_i + 1} "
        f"({'finest' if _i == 0 else 'coarsest' if _i == 5 else 'mid-size'} detail); "
        "1 = unchanged."
    )

for _i in range(6):
    CONTROL_HINTS.setdefault(
        f"Layer {_i + 1} denoise",
        f"Noise removed from layer {_i + 1} before its gain (soft threshold, in noise sigmas); "
        "the finest layers need it most.",
    )


# Simple mode (docs/design/ux-audit.md phase 4): five sliders over the Auto recipe. Each macro
# is a factor (1 = what Auto chose, 0 = that part off, 2 = twice as strong) or an offset
# (brightness, contrast: 0 = Auto). They never touch the recipe themselves: the app keeps Auto's
# recipe as the base and asks for base + macros, so Auto's output is unchanged at the defaults.
# (key, label, min, max, default, hint)
MACROS: list[tuple[str, str, float, float, float, str]] = [
    (
        "sharpen",
        "Sharpen",
        0,
        3,
        1,
        "Deconvolution and wavelet detail together; 100 % = as Auto chose",
    ),
    (
        "noise",
        "Noise reduction",
        0,
        3,
        1,
        "Brightness and colour noise reduction; 1 = as Auto chose",
    ),
    (
        "brightness",
        "Brightness",
        -0.5,
        0.5,
        0,
        "Lighter or darker overall, on top of Auto's levels",
    ),
    (
        "contrast",
        "Contrast",
        -0.5,
        0.5,
        0,
        "Local contrast and the levels' contrast, on top of Auto",
    ),
    ("colour", "Colour", 0, 2, 1, "Colour saturation; 1 = as Auto chose, 0 = grey"),
]
MACRO_DEFAULTS = {k: d for k, _, _, _, d, _ in MACROS}


def _clip(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def apply_macros(base: dict[str, Any], macros: dict[str, float]) -> dict[str, Any]:
    """The recipe ``base`` (as Auto made it) with the simple sliders applied.

    Steps changed by a macro become manual (``auto`` false) so a later render keeps the values;
    at the default values ``base`` comes back unchanged (a deep copy)."""
    r: dict[str, Any] = copy.deepcopy(base)
    m = {**MACRO_DEFAULTS, **{k: float(v) for k, v in macros.items() if k in MACRO_DEFAULTS}}

    def step(name: str) -> dict[str, Any]:
        s: dict[str, Any] = r.setdefault(name, {})
        s["auto"] = False
        return s

    k = m["sharpen"]
    if k != 1:
        w = step("wavelets")
        gains = [float(g) for g in w.get("gains", [1.0, 1.6, 1.5, 1.25, 1.1, 1.0])]
        w["gains"] = [round(_clip(1 + (g - 1) * k, 0, 10), 4) for g in gains]
        if k > 1 and gains:  # the finest layer, which Auto leaves alone, joins in gently
            w["gains"][0] = round(_clip(w["gains"][0] + 0.3 * (k - 1), 0, 10), 4)
        d = step("deconv")
        d["iterations"] = round(_clip(float(d.get("iterations", 12)) * min(k, math.sqrt(k)), 0, 60))
        if k > 1:  # stronger detail rings further inside the limb: guard a wider band
            dr = step("dering")
            dr["width_px"] = round(
                _clip(float(dr.get("width_px", 3.0)) * (1 + 0.6 * (k - 1)), 1, 12), 2
            )
        if k == 0:
            d["enabled"] = False
            w["enabled"] = False
    k = m["noise"]
    if k != 1:
        n = step("denoise")
        n["strength"] = round(_clip(float(n.get("strength", 1.0)) * k, 0, 4), 4)
        n["chroma"] = round(_clip(float(n.get("chroma", 1.0)) * k, 0, 4), 4)
        if k == 0:
            n["enabled"] = False
    b, c = m["brightness"], m["contrast"]
    if b != 0 or c != 0:
        lv = step("levels")
        lv["enabled"] = True
        lv["brightness"] = round(_clip(float(lv.get("brightness", 0.0)) + b, -0.5, 0.5), 4)
        lv["contrast"] = round(_clip(float(lv.get("contrast", 0.0)) + c, -0.8, 1.5), 4)
    if c != 0:
        lc = step("local_contrast")
        lc["strength"] = round(_clip(float(lc.get("strength", 0.4)) * (1 + 2 * c), 0, 2), 4)
    push = max(m["sharpen"] - 1, 4 * b, 4 * c)  # what drives bright zones past white
    if push > 0:
        lv = step("levels")
        lv["rolloff"] = round(max(float(lv.get("rolloff", 0.0)), _clip(push, 0, 1)), 4)
    k = m["colour"]
    if k != 1:
        co = step("color")
        co["enabled"] = True
        co["saturation"] = round(_clip(float(co.get("saturation", 1.0)) * k, 0, 2.5), 4)
    return r
