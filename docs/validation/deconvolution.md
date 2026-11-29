# Deconvolution methods and the moon PSF (2026-11-29)

Owner's request: several deconvolution methods, and a PSF measured on a moon in the image, as
demonstrated on Cloudy Nights ("Deconvolving Saturn with an image of one of its moons", Borodog with
David Biggs, Nov 2026). The thread gives the idea and results, not an algorithm; ours is the usual
empirical-PSF pipeline, written from scratch (`core/postprocess/psf.py`, `core/postprocess/deconv.py`).

## What is implemented (Process tab, Sharpen → Deconvolution)

- **Method:** Richardson–Lucy (with damping), Richardson–Lucy + total variation (Dey et al. 2006),
  Wiener (one pass). Kernels are true convolutions (the old code correlated, which only mattered
  for symmetric kernels).
- **PSF:** Auto (moon if usable, else Gaussian), Gaussian, Moffat, Moon in the image, Star/PSF image.
- **Moon PSF:** ephemeris positions → actual peak; rejected when the disc is too large for a point
  (Titan, disc ≥ 0.6 × blur FWHM), S/N < 15, near the planet or rings, in transit/occulted/eclipsed;
  glow removed with a robust plane on an annulus; centroid-centred (a PSF shift only shifts the
  result, centroid keeps the planet where its measurement says); wings smoothed (0.7 px) and soft-
  thresholded (0.5 σ); per channel only when every channel has S/N ≥ 25; usable moons averaged
  (weights S/N²). The panel shows the kernel, the moon(s), FWHM, elongation, S/N; the tool tip lists
  every moon with its verdict.
- **Auto:** with a measured PSF (the whole blur, not the cautious Gaussian part) 3–10 iterations,
  damping ≥ 0.3.

## Synthetic truth (tests/test_deconv_psf.py)

Banded planet + point moon, blurred by an asymmetric coma-like kernel, glow gradient, noise.

| Check | Result |
|---|---|
| Moon PSF vs true kernel (correlation, centroid-aligned) | 0.989 |
| RMS error on the disc: none / Gaussian (same FWHM) / moon PSF | 0.0548 / 0.0494 / 0.0479 |
| Kernel border after glow removal | < 1 % of the peak |
| Mirrored kernel (correlation instead of convolution) | moon brightness < half of the correct one |

A symmetric Gaussian cannot undo the lobe; with a strong lobe it did not even beat no deconvolution.

## Real data: Saturn 2026-11-08 (owner's rolling series, conv/)

Moons found on `2026-11-08-2043_8-Saturn_derot_preview.tif`: **Dione used** (S/N 23, FWHM 3.7 px,
elongation 0.03); Titan rejected (disc 5.3 px ≈ the blur), Tethys behind/in front of the planet,
Enceladus too close to the rings, Mimas too faint (S/N 14).

![No deconvolution / Gaussian / Dione RL / Dione RL+TV](img/deconv-moon-psf-saturn-2026-11-08.jpg)

![Dione PSF (sqrt stretch)](img/psf-dione-2026-11-08.png)

The gain here is modest: these are AS!3-sharpened `_conv` stacks and collimation was good (round
PSF), so there is little asymmetric blur to remove. The Dione PSF gives slightly crisper ring edges
and belts than the Gaussian with no new halos. Expect more on raw stacks and on miscollimated nights.

## Derotated images: the moon PSF from the source stacks (owner approved)

A derotated image's moons are taken from the reference frame only, so the image itself shows just
that frame's blur. For an image with a derotation log (`<image>.derot-log.json`), Auto/Moon now
measures the moon in **every source stack** instead, with the stack's own measurement:

1. each stack's usable moons are cleaned and centred like before, each channel scaled to flux 1;
2. the cut-out is turned into the output's orientation and scale (derotated images are usually
   unmirrored and rotated; a plain linear resample, so noise stays noise);
3. the cut-outs are co-added with the derotation's stacking weights (moons within one stack by
   S/N²), and only then thresholded and made into a kernel - so a moon too faint in any single
   stack adds up (S/N grows about with √N);
4. a moon much wider than the sharpest moon in the same stack (×1.4) is rejected: on 2026-11-08
   "Mimas" next to the rings measured 5-7 px against Dione's 3.4-3.9 px (ring light), not a point.

Derotation itself is unchanged: nothing is sharpened inside it.

| Saturn 2026-11-08, `2043_8` output | Moon(s) | FWHM | Elongation | S/N |
|---|---|---|---|---|
| Dione in the derotated image | Dione | 3.3 px | 0.05 | 17 |
| Dione in its 6 source stacks, co-added | Dione (6 of 6 stacks) | 3.1 px | 0.12 | 29 |

In single stacks Dione had S/N 13-16, so a per-stack threshold of 15 used only some of them; the
co-added version uses all six. Neighbouring outputs of the rolling series get similar PSFs (FWHM
3.35-3.75 px); per-channel kernels need S/N ≥ 40 per channel, so borderline frames do not switch
kernel type within an animation.

![PSF: Dione in the image (left) and co-added over 6 stacks (right)](img/psf-dione-image-vs-stacks-2026-11-08.png)

![Deconvolution with each PSF](img/deconv-stacked-moon-psf-2026-11-08.jpg)

The two results are nearly identical on this night (stable seeing, good collimation, already
sharpened `_conv` stacks): the reference frame's blur was representative. The stacked PSF is
cleaner (fewer noise specks around the core) and will matter more when the seeing changes within
the derotation window.

Bugs found on the way: per-channel normalisation by a plain sum (≈ 0 for one green cut-out with a
slightly over-subtracted background) blew the noise up to 10⁸ and erased the data; channels are now
normalised by their positive flux within the cut-out.
