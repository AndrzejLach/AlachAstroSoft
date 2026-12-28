# Ephemeris → Planner: UX / UI audit (2026-12-13)

Screen as the owner saw it: Jupiter, night of 2032-02-01, "not tonight" (highest 13° at 09:14 UT, in daylight).
Before screenshots: `out/compare/ephem-before-2032-02-01.png` (the owner's case) and
`out/compare/ephem-before-2027-01-18.png` (a good night with events). Proposal wireframe:
`out/compare/ephem-proposal-mockup.png`.

## 1. What an imager needs first, in this order

1. **Verdict**: can I image this planet this night? How long?
2. **When**: the observable window (UT, local beside it) and the best moment (highest in darkness).
3. **How high / how good**: altitude and airmass at the best moment and at the moment I'm looking at.
4. **What happens**: GRS on the CM, moon transits, shadows, double shadows, mutual events — tonight first.
5. **What it looks like**: the disc at the moment, the moons around it.
6. Context, rarely: season trend, disc geometry (P, De, Ds, phase, distance), limits.

The current screen gives all six the same weight, and puts 1 and 4 in the least visible places.

## 2. Findings

| # | Where | Problem | Severity |
|---|-------|---------|----------|
| F1 | Fact strip | The verdict ("not tonight" / "9.7 h") is the 6th of six equal facts, in 13 pt regular, last on the right. It is the answer the screen exists for. | high |
| F2 | Disc + cursor | On a night with nothing observable the cursor goes to the highest point, which is in daylight (09:14 UT, Sun +15°). The disc shows a perfect Jupiter that cannot be seen, with no warning. | high |
| F3 | Sidebar | Events (the "what's happening") sit at the bottom of the sidebar, below Limits and Season; on a good night the first event is below the fold. | high |
| F4 | Sidebar | Empty events: "No events to show." in its own card, with no reason (filtered? nothing in range? planet too low?). | medium |
| F5 | Fact strip | Titles carry the limits: "Dark (Sun < -12°)", "Observable (> 20°)". The limits are already in the sidebar; the titles are long and grey. | medium |
| F6 | Fact strip, events, inspector | UT and local stacked on two lines in every fact: six facts × two lines to read; the local line is 11 pt grey. | medium |
| F7 | Fact strip | "Highest" shows a time in daylight with no hint that it is; "Rises 05:30 / Sets 13:01" reads as an evening plan. | medium |
| F8 | Inspector | Units in labels: "Diameter (″)", "P (°)", "De (°)", "Phase (°)". Values over-precise for planning: 351.062, 0.99835, 6.071616. | medium |
| F9 | Inspector | Order: Sky → CM → Disc (8 rows of geometry) → Moons strip. The moons strip (more useful) is below the fold and cut off; the 360 pt canvas is taller than the space. | medium |
| F10 | Inspector | Header is the moment in 11 pt grey ("09:14 UT · 10:14"), the same weight as section headers, though everything below depends on it. | medium |
| F11 | Inspector | "GRS on the CM" sits under Central meridian: it is an event, and only the next one, with no "in 2 h". | low |
| F12 | Timeline | Event lanes float above the plot with no labels (an amber bar, a dot, a diamond): you cannot tell Io from Europa from the GRS. | medium |
| F13 | Timeline | Three-line tick labels (UT, local, CM II) under every tick: 33 small grey numbers. CM per tick is rarely read; CM at the moment is. | low |
| F14 | Season | Footer "A year around this night; click a date to open it" floats between Season and Events; the readout line repeats the three values above it. | low |
| F15 | Season | When the night is not observable, the season strip knows the next observable night but nobody says it. | medium |
| F16 | Disc | Caption "Planet's north up" repeats the selected segment; the map name "opal-jupiter-2025a_map_III" is a file name. | low |
| F17 | Disc | The "Names" toggle is drawn in system blue when on (a glass toggle; the graphite swap does not reach it). | low |
| F18 | Sidebar | Limits (set once) sit above Season and Events (read every night). | low |
| F19 | Timeline legend | "Times UT · local" on the far right is the only place saying what the two rows mean. | low |

What works and stays: the altitude timeline with twilight shading and the drag cursor; the cursor pill; the live globe;
the moon strip; one-click "Open in Simulation"; the season strip itself.

## 3. Proposed hierarchy (wireframe: `out/compare/ephem-proposal-mockup.png`)

**Stage header = verdict** (replaces the fact strip)
- Line 1, 26 pt Geist semibold: "9.7 h observable" (ink) or "Not observable this night" (amber).
- Line 2: the window "19:40 – 05:13 UT · 20:40 – 06:13 local", or why not: "Highest 15° at 09:04 UT, in daylight (Sun +17°)".
- Line 3, muted: "Best 00:33 UT · 52° · airmass 1.27", or "In darkness it reaches 8° at 04:58 UT · limit 20°".
- One row of facts: Sunset · Dark · Rises · Transit · Sets, each "15:22 UT 16:22" on one line
  (local beside UT, smaller and muted; owner's 2026-12-12 rule kept). Titles without limits.

**Cursor**: on a night with nothing observable it goes to the highest point *in darkness* (Sun below the limit),
not into daylight. When the moment itself is in daylight, below the horizon or below the limit, an amber badge on the
disc says so ("Daylight · Sun +17° at this moment").

**Inspector = the moment**
- Header "At 00:23 UT" in 17 pt, "01:23 local · Mon 19 Jan" under it.
- Sky: Altitude, Airmass (amber below the limit), Azimuth with compass point, Sun (with "twilight"/"day").
- Next: the next two events after the moment (GRS on the CM with "in 2 h 16 m").
- Central meridian: I, II, III.
- Moons tonight: the strip, moved up and sized to fit.
- Disc: folded by default to one line ("44.4″ · P 21.8° · De −0.5°"); open shows the rest, units in the values,
  sensible precision (diameter 0.1″, angles 0.1°, illuminated %, distance 0.001 AU).

**Sidebar = choose and look ahead**
- Planner | Table, planet, night stepper, Tonight.
- Events right below (moved up); empty state says why ("Nothing observable in the next 30 nights.").
- Season (with "Next observable night: 9 Apr" when this one is not).
- Limits last (folded into one line until opened).

**Timeline**: lane labels (GRS, Io, Eu, Ga, Ca) at the left of the event lanes; ticks UT + local only;
the CM moves into the cursor pill ("00:22 UT · 52° · CM II 8°"); legend names the event lanes.

## 4. Out of scope here
Table mode; Simulation; the service API (everything above is computed from data the app already has, except
"next observable night", which the season strip already carries per night).

## 5. Implemented (2026-12-13, owner: "all six")
- Verdict header (`PlannerVerdict.swift`: `EphemerisStore.verdict`, `VerdictHeader`) replaces `NightSummary`.
  Times on one line, local beside UT; the facts row drops local times when the stage is narrow.
- Moment on a night with nothing observable: highest in darkness, else in twilight (`bestUnobservable`), never
  daylight while there is a choice. On 2032-02-01 Jupiter rises after dark ends, so the moment goes to twilight.
  `momentWarning` puts an amber badge on the disc (below the horizon / daylight / low / twilight).
- Sidebar: Target, Night, Events, Season, Limits (folded to one line). The events' empty state explains itself
  inside the Events section. Season: values only on hover; "Next observable night: …" (a link) or
  "Not observable in the coming year" when the shown night has none.
- Inspector: "At hh:mm UT" heading; Sky with units in the values (altitude and airmass amber below the limit,
  azimuth with a compass point, Sun with day / twilight / dark); Next (two events, "in 2 h 16 m" / "until …",
  click to show); Central meridian I / II / III; Moons tonight (strip 260 pt, positions folded); Disc folded to
  a summary line, values rounded with units.
- Timeline: event marks labelled (Io, Eu→Ga, GRS, Eu+Io) in taller lanes; ticks UT + local only; the CM moved
  into the moment's label.
- Disc: the orientation caption is gone (the badge takes its place); "Map: <reference map title>"; the Names
  toggle is graphite when on.
- No site (owner): one empty state in the middle, "Where do you observe from?" with "Set the site…" (the view bar
  stays at the top); the sidebar and inspector no longer repeat it. Saving or clearing the site in Settings reloads
  the planner at once (`EphemerisStore.siteChanged`). `out/compare/ephem-after-nosite.png`.
Before / after: `out/compare/ephem-before-after-2032-02-01.png`, `out/compare/ephem-before-after-2027-01-18.png`.
Self-test: verdict on a good night, the 2032-02-01 verdict and its moment out of daylight, the badge.
