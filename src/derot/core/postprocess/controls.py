"""The manual controls of every post-processing step (shared by the Qt and native UIs).

Each entry: (field, index or None, label, min, max, single step, decimals). For ``align``
each control has two parts (x and y shift).
"""

from __future__ import annotations

# (step, field, index or None, label, min, max, single step, decimals)
CONTROLS: dict[str, list[tuple[str, int | None, str, float, float, float, int]]] = {
    "align": [
        ("shifts", 0, "R shift x/y", -5, 5, 0.05, 2),
        ("shifts", 1, "B shift x/y", -5, 5, 0.05, 2),
    ],
    "denoise": [("strength", None, "Strength", 0, 4, 0.1, 2)],
    "deconv": [
        ("sigma", None, "PSF width (px)", 0.3, 6, 0.1, 2),
        ("iterations", None, "Iterations", 0, 60, 1, 0),
        ("damping", None, "Damping", 0, 0.9, 0.05, 2),
    ],
    "wavelets": [("gains", i, f"Layer {i + 1} gain", 0, 4, 0.05, 2) for i in range(6)],
    "dering": [
        ("strength", None, "Strength", 0, 1, 0.05, 2),
        ("width_px", None, "Edge width (px)", 1, 12, 0.5, 1),
    ],
    "levels": [
        ("black", None, "Black point", 0, 0.5, 0.001, 3),
        ("white", None, "White point", 0.05, 1, 0.005, 3),
        ("gamma", None, "Gamma", 0.3, 3, 0.05, 2),
        ("brightness", None, "Brightness", -0.5, 0.5, 0.01, 2),
        ("contrast", None, "Contrast", -0.8, 1.5, 0.02, 2),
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
}
TITLES = {
    "align": "RGB alignment",
    "denoise": "Denoise",
    "deconv": "Deconvolution",
    "wavelets": "Wavelets",
    "dering": "Deringing",
    "levels": "Levels",
    "local_contrast": "Local contrast (HDR)",
    "color": "Colour",
    "moons": "Highlight moons",
}
