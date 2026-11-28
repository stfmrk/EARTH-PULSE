# KRIZA interface – design review and redesign

Done with the `apple-design` skill (github.com/dickwu/apple-design-skill), "design improvement mode".
KRIZA is a web app, so Apple's foundations apply (accessibility, colour, typography, layout, writing); macOS-only conventions such as a native menu bar do not.

References opened: `accessibility.md`, `color.md`, `dark-mode.md`, `typography.md`, `layout.md`, `materials.md`, `buttons.md`, `segmented-controls.md`, `lists-and-tables.md`, `maps.md`, `alerts.md`, `designing-for-macos.md`, `cross-platform.md`.

## Thesis

One job: show what is about to happen and how much time is left. The element the design is remembered by is the **horizon strip** – three numbers, risk now · 24 h · 72 h – on every site row, tooltip and panel.

## Review of the previous interface: Needs work

| Sev. | Finding | Guideline | Fix made |
|---|---|---|---|
| Critical | Risk level was carried by colour only (marker fill, row border) | `color.md`, `accessibility.md`: information must not depend on colour alone | Level glyphs differ in shape and mark (dot, circle, diamond, circle with "!"); forecast-only is dashed and hollow; every row shows the scores as numbers |
| High | Dark-only palette | `dark-mode.md`: work in both appearances, no app-specific appearance setting | Role-named tokens with light and dark values that follow the system; no toggle |
| High | Red meant both "red risk" and "dangerous button"; cyan meant action, forecast, progress and routes | Skill, Lens 3: one colour means one thing | Blue = actions and routes only. Green/yellow/orange/red = risk level only. Amber badge = exercise only |
| High | The site drawer floated over the map and hid the site | `maps.md`: keep the location visible while its card is shown | Site panel is a trailing column; the map resizes and recentres |
| High | "Declare crisis" used the destructive style as the primary action; cancel/close had no safeguard | `buttons.md`: primary role is not for destructive actions. `alerts.md`: irreversible actions need a way out | Primary = accent fill. Destructive = red label on neutral fill. Hard-to-undo actions need a second click within 4 s instead of an alert |
| Medium | Text at 10.5–11.5 px; six cramped tabs | `accessibility.md`, `typography.md`: desktop default 13 pt, minimum 10 pt | Body 13 px, secondary 12 px, floor 11 px. Tabs became a sidebar with counts |
| Medium | List rows were clickable `div`s; no focus ring | `accessibility.md`: keyboard use | Rows are buttons, visible focus ring, labelled icon buttons |
| Medium | Unicode symbols as icons (⌖ × ⚠) | Skill, Lens 3: one icon language, vector, labelled | One 16 px stroke icon set, `aria-label` on icon-only buttons |
| Medium | Mixed capitalisation | `buttons.md`: title-style capitalisation | English buttons and headings in title case; Bulgarian keeps sentence case |
| Low | Template look: near-black with a single cyan accent | Skill, Lens 3 | Neutral system surfaces; the horizon strip is the only bold element |

## Tokens

| Role | Light | Contrast | Dark | Contrast |
|---|---|---|---|---|
| Window | `#F5F5F7` | – | `#161617` | – |
| Surface | `#FFFFFF` | – | `#1D1D1F` | – |
| Label | `#1D1D1F` | 16.8:1 on surface | `#F5F5F7` | 15.5:1 |
| Secondary label | `#636366` | 5.5:1 on window | `#A1A1A6` | 6.5:1 |
| Accent (text) | `#0066CC` | 5.6:1 | `#2997FF` | 5.6:1 |
| Accent fill + white | `#0071E3` | 4.7:1 | `#0071E3` | 4.7:1 |
| Destructive label | `#D70015` | 5.4:1 | `#FF6961` | 6.0:1 |
| Exercise badge | `#8A4B00` on `#FFF4D6` | 6.2:1 | `#FFD60A` on `#3A2F00` | 9.4:1 |
| Level red glyph, white "!" | `#D70015` | 5.4:1 | `#FF453A` | – |
| Satellite (text, chips, rings) | `#8944AB` | 6.0:1 on surface, 5.1:1 on its chip | `#DA8FFF` | 7.5:1, 5.4:1 on its chip |

Level yellow is `#FFCC00` (1.5:1 on white), so its glyph carries a `#7A5C00` outline (6.3:1) and the level is never text in that colour.

Type: system UI stack, 13/12/11 px, weights 500/600, tabular numerals for all figures; monospace only for the agent log and product names.
Controls: 28 px high, 7 px radius. Lists: grouped, 10 px radius, hairline separators.
Material: blur is used once, on the map legend floating over content; it turns opaque under "reduce transparency".
Motion: none.

```
regular (≥1180 px)                                   compact
┌──────────────────────────────────────────────┐   ┌──────────────┐
│ КРИЗА  [Exercise]  status      Run Cycle BG|EN│   │ top bar      │
├────────┬───────────┬───────────────┬─────────┤   │ sections ⇄   │
│sidebar │ section   │ map           │ site    │   │ section      │
│8 items │ content   │  legend       │ panel   │   │ map          │
└────────┴───────────┴───────────────┴─────────┘   │ site panel   │
                                                   └──────────────┘
```

## Satellite emphasis (follow-up)

Purple is reserved for satellite observations, so one colour keeps one meaning: purple chips name the satellite that drove a value, purple rings mark sites with a satellite detection, purple triangles mark fire hotspots. The Satellite section sits second in the sidebar, the overview opens with a Satellite Picture card, and the site panel puts Satellite Evidence directly under the horizon strip. Satellite imagery is a base-map choice, not decoration: OpenStreetMap stays the default so risk glyphs stay legible.

## Second pass

- Would this plan fit any dashboard? The surfaces would; the horizon strip and shape-coded levels would not – they exist because this product is about lead time.
- Removed: the section-title uppercase tracking, the per-row coloured borders, the separate "forecast" tag (the dashed glyph and the strip already say it).
- Not verified: inverted map tiles in dark appearance (no tile access in the build environment), screen-reader order, 200 % text zoom.
