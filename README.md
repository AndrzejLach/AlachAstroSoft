# AlachAstroSoft

A native macOS (Apple Silicon) tool for planetary imagers: ephemerides, image measurement,
derotation, post-processing and whole-night batch runs. It replaces the parts of WinJUPOS a
planetary imager uses day to day, with a modern UI and bulk processing.

- App: `dist/AlachAstroSoft.app` (build with `./scripts/build_app.sh`), or `uv run derot-ui`
- CLI: `uv run derot --help` (the package and command are called `derot`)

## Recommended workflow

Derotate **unsharpened** stacks and sharpen only the final result: sharpening each stack first
amplifies noise and seeing artefacts that derotation then smears together. Measuring, though, is
more accurate on a sharpened stack, whose limb is crisper. So the stacks come in pairs:

1. **AutoStakkert!3**: save both the unsharpened and the sharpened stack, with the same crop.
   AS!3 writes `<name>.tif` (raw) and `<name>_conv.tif` (sharpened). Another suffix works too:
   `--conv-suffix _ws`, or `[pairing] suffix = "_ws"` in the night's `derot.toml`.
2. **Measure**: Measure tab → *Auto-measure all*, or `derot measure <folder>`. Each pair is
   fitted on the `_conv` image, and both files get a sidecar. The raw one records
   `"measured_on": "<name>_conv.tif"`. The capture time comes from the raw file.
3. **Derotate**: Derotate tab, or `derot derotate <folder>`. Each epoch gives two outputs from
   the same geometry, reference frame, weights and moon/ring handling:
   - `<time>-<Planet>_derot.tif`: from the raw stacks, unsharpened 16-bit. This is the main
     output.
   - `<time>-<Planet>_derot_preview.tif` + `.png`: from the `_conv` stacks, for a quick look.

   `--outputs raw` or `--outputs preview` gives just one of them.
4. **Check the preview** for quality: seams, ghost moons, frames to leave out (untick them in
   the Derotate tab and run again).
5. **Sharpen/denoise the raw derotated result once** for the final image: Process tab, or
   `derot process <folder>/derotated/*_derot.tif --recipe auto`.

A whole night in one go: `derot night <night folder>` (measure + derotate both outputs, with an
optional `postprocess` recipe in the preset, applied to the raw output).

Notes:
- A pair is made only when both images have identical dimensions. Otherwise both files are
  treated as unpaired, and a warning is logged.
- Unpaired files are listed in the batch summary. A raw stack without a twin gives only the main
  output. A `_conv` stack without its raw twin gives only the preview, with a warning that the
  main output is missing.
- Derotation never sharpens. The preview looks sharp only because its inputs were sharpened.

## Development

See `CLAUDE.md` for the architecture, conventions, commands and decisions log.

```bash
uv sync
uv run pytest
```
