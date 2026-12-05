# Collimation helper (Phase 7)

Approved by the owner on 2026-12-01. Concept: the "Star Test Bench" artifact
(https://claude.ai/artifact/9feBht6cGyQEm5K4AnSvDr): read a defocused star, tell which primary-mirror
screw of a GSO 8" Classical Cassegrain to turn, by how much and which way.

## Model

- **Reading** (`core/collimate/measure.py`): one frame -> outer disc circle (radial half-level edges,
  robust Kåsa fit), secondary-shadow circle (dark mask inside 0.88 R, eroded by ~3.5 % R so vane
  shadows vanish, then a robust edge fit), offset = (shadow - disc) / R in **image coordinates**
  (x right, y down). Also: obstruction, hole depth, saturation, star distance from the frame centre,
  warnings (defocus more, saturated, too faint, off-axis, touching the edge).
- **Averaging** (`average.py`): seeing makes single frames noisy; readings in one *segment* (between
  two recorded turns) are combined with outlier rejection into a mean and standard error.
- **Response** (`calibrate.py`): screw turns move the offset linearly, Δo = M·(U·t), with
  U = unit vectors of screws A, B, C (at 90°, 210°, 330°, seen from behind, A on top) and M a
  similarity (scale x rotation, possibly mirrored). M is fitted from every recorded step (complex
  least squares, both parities, the better residual wins). Two probes (A then B) determine it fully,
  including the mirror parity, so camera rotation, cell clocking, barlows or diagonals never need to
  be known. Every later correction refines M.
- **Advice** (`solve.py`): the turns that null the offset with Σ turns = 0 (focus does not move):
  v* = M⁻¹(-o), t = (2/3)·Uᵀv*. Deadband 1/128 turn; "collimated" when |o| is below the tolerance
  or within 2 standard errors.
- **Turn sign**: + = clockwise as seen from behind the telescope. Amber = clockwise, blue =
  counter-clockwise (colour-coded, not only glyphs).
- **Simulator** (`synth.py`): renders defocused stars (annulus, secondary, spider, seeing blur,
  noise) for a hidden rig, so the whole loop can be practised and tested without a telescope.

Feel-tuned simulator constants are not a ray trace; the real-rig path uses no constants at all.

## Frame sources

| # | Source | Status |
|---|---|---|
| 7a | Watched folder (ASICap / FireCapture snapshots, short AVI/SER), simulator | built |
| 7b | ScreenCaptureKit on the ASICap preview window (region, follow star) | built |
| 7c | ZWO ASI SDK direct (only when ASICap is closed) | optional |

Owner's choice: keep ASICap open (manual exposure/gain, histogram peak ~50-70 %, star centred,
donut radius ~100-200 px, one side of focus for the whole session).

## Live window (7b)

ScreenCaptureKit streams the chosen window (5 fps, BGRA). Each frame is turned into 8-bit grey in
the app (only the selected region, binned to at most 900 px) and pushed as base64 JSON to
`/api/collimate/push`; a frame is dropped while the previous one is being measured. The stage shows
exactly the pushed frame, so a rectangle dragged on it maps back to a normalised window region.
"Follow the star" re-centres the region when the star drifts more than 12 % from its centre.
Display levels are the capture program's stretch and the window is not the sensor, so saturation,
faint and off-axis warnings are off for this source (`MeasureOptions.display`). Needs the Screen
Recording permission. macOS ties that grant to the app's code signature: an ad-hoc signature is the
build's own hash, so every rebuild lost it while System Settings still showed the switch on. The
build scripts therefore sign with a stable identity: `$DEROT_SIGN_IDENTITY`, else the self-signed
"AlachAstroSoft Local" code-signing certificate in the owner's login keychain (created 2026-12-03,
10 years, not trusted system-wide, which signing does not need), else ad hoc. The designated
requirement is then the bundle id + that certificate, so the grant survives rebuilds. To recreate
the certificate on another Mac: openssl req -x509 with keyUsage digitalSignature and
extendedKeyUsage codeSigning, export to .p12, `security import ... -T /usr/bin/codesign`.
Testing note: an app started from a terminal or by Claude borrows that parent's Screen Recording
permission, so only an app opened from Finder/Dock proves its own grant.

Not every bright thing in a window is a star: readings must pass shape checks (round edge on most
rays, every ring sector lit, dark surroundings, dark centre), up to three bright blobs are tried,
and the live stream is first cropped to the window's preview (flat, non-black interface masked).
When the star is lost the offset, advice and level warnings disappear instead of showing the last
value. "Practise on a simulator window" shows a hidden rig in a window of the app that is captured
like ASICap's, so the whole live path can be practised indoors.

## Telescope types (2026-12-05)

The tab follows the active setup's scope type (`core/collimate/profiles.py`). The screw response is
still learned from the two probes, so a profile changes only the words, the diagram, the side the
turns are seen from, the probe size, the largest advised turn and the checklist:

| Type | Adjusted | Seen from | Probe / largest turn | Notes |
|---|---|---|---|---|
| Newtonian | primary (knobs + locks) | behind | 1/8 / - | laser or Cheshire first; loosen the locks |
| Schmidt-Cassegrain | secondary, 3 screws, no bolt | front | 1/16 / 1/8 | never loosen all three; re-centre each turn |
| Maksutov-Cassegrain | primary push-pull | behind | 1/8 / - | many small Maks have no screws |
| Classical Cassegrain | primary push-pull, or secondary | behind / front | 1/8 / -, 1/16 / 1/4 | "Adjust" picker |
| Ritchey-Chrétien | secondary first, then primary | front / behind | 1/16 / 1/4, 1/8 / - | primary judged at the field edge |
| Refractor | not supported | | | no central obstruction to measure |

No setup -> the stage asks to set one up (button to Settings -> Scopes); a refractor or "other" ->
the reason and the same button. The expected obstruction comes from the scope, else the type's
typical value. Session log version 2 records the profile and element.
Changing the setup (setup menu or Settings) while a source runs starts a new session for the new
telescope on the same source (`POST /api/collimate/telescope`; the old session's log is saved, the
calibration starts again); a setup that cannot be collimated stops it. A stopped session always
shows the start screen again (camera, live window, folder, simulator).

## Service

`/api/collimate/*` (see `service/collimate_api.py`): `GET profile` (telescope + readiness), open a source
(409 with the reason when the setup is missing or unsupported), `POST element`, poll state, record turns
(probe or applied advice), undo, reset, PNG of the last frame. Session log:
`<folder>/collimation/<UT>.collimate.json`.

## UI

Collimate tab: live stage with fitted circles and a 5x offset arrow, trail of recent offsets,
Telescope section (setup, type, Adjust picker, hardware, "Before you start"), cell diagram seen
from the element's side with per-screw advice, calibration steps, convergence chart,
night-vision red mode.
