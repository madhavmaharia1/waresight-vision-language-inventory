# Frontend theme

The console uses a single IBM Carbon-inspired dark theme. No functionality depends on it; every change is
CSS plus one icon component.

## Principles

| Decision | Reason |
|---|---|
| **AMOLED black canvas** (`#000`) | the target is a wall-mounted or dim warehouse office display; pure black reduces glare and lets state colours carry meaning |
| **One type family** — IBM Plex Sans | the previous build mixed system fonts and five weights (550/650/750/800/900), which read thin and inconsistent |
| **Three weights only** — 400 body, 500 emphasis, 600 headings | every element is either body text, a value that needs emphasis, or a heading |
| **IBM Plex Mono for values only** — slot IDs, timestamps, counts | alignment matters for numbers; nowhere else |
| **Carbon blue 60** (`#4589ff`) as the only accent | one accent keeps state colours unambiguous |
| **Flat surfaces with 1px borders** | depth from borders rather than shadows, which vanish on black |
| **0 / 2px radii** | Carbon geometry; no pill shapes |

## Tokens

All colours and sizes live in `src/app.css` as custom properties. Components reference tokens, never raw
colours, so a change happens in one place.

| Group | Tokens |
|---|---|
| Surfaces | `--bg` `#000`, `--bg-1` `#0a0a0a`, `--bg-2` `#121212`, `--bg-3` `#1c1c1c`, `--bg-hover`, `--bg-selected` |
| Borders | `--border` `#262626`, `--border-strong` `#393939` |
| Text | `--text` `#f4f4f4`, `--text-2` `#c6c6c6`, `--muted` `#a8a8a8`, `--faint` `#6f6f6f`, `--disabled` `#525252` |
| Accent | `--primary` `#4589ff`, `--primary-hover` `#78a9ff`, `--primary-wash` |
| State | `--green` `#42be65`, `--amber` `#f1c21b`, `--red` `#fa4d56`, `--purple` `#be95ff`, `--orange` `#ff832b` (Carbon support palette) |
| Type | `--font`, `--mono`, `--w-regular` 400, `--w-medium` 500, `--w-semibold` 600 |

State colours are reserved for state. Blue means "interactive or informational"; green, amber, red and
purple mean occupied, pending, damaged and review respectively.

## Components

| Class | Carbon equivalent |
|---|---|
| `.btn` | tertiary button (grey fill); `.primary` = primary; `.ghost` = ghost; `.danger` = danger outlined |
| `.badge` | tag, squared with a 2px radius, flat fill |
| `.panel` | tile with a hairline border and a header rule |
| `.kpi` | metric tile, tabular figures, label above and note below |
| `.table-wrap` / `table` | data table: sticky medium-weight header, 1px row rules, hover row |
| `input` / `select` / `textarea` | text input: filled, borderless except the bottom rule, blue focus ring |
| `.tabs` / `.tab` | contained tabs with a 2px active underline |
| `.slot-tile` | state carried by a 3px left border, not by a coloured fill |
| `.progress` | 4px track |

Icons are inline SVG in `src/lib/components/Icon.svelte`, 16px, 1.4px stroke, `currentColor`, squared
line caps to match the type. They are not an icon font, so they stay crisp at any zoom and cost nothing.

## Things that were deliberately changed from the previous theme

1. **Font.** Was system sans with five weights; now IBM Plex Sans with three, loaded from Google Fonts with a
   local fallback stack.
2. **Corners.** Radii went from 6–10px to 0–2px.
3. **Badges.** Pills became squared tags.
4. **Buttons.** Rounded grey became Carbon's square fill, with the primary action in blue.
5. **Slot tiles.** Were filled by state; now use a left border so text contrast stays constant regardless of
   state.
6. **Grids.** `.grid` is a transparent layout container; hairline separators belong to `.list` and
   `.zone-grid` only, where every child really is a cell. This avoids stray dark bands when a grid is
   nested inside a panel or given a custom `gap`.
7. **Inline colours.** Three hard-coded hex values in Svelte files were replaced with tokens.

## Verifying

```bash
cd frontend
yarn check     # 0 errors, 0 warnings
yarn build     # adapter-node output
```

To screenshot the theme for the report: run the app, open `/` at 1600×900, then `/zones/zone-A`, `/review`,
`/chat` and Settings → Knowledge. Each is one of the figures listed in Appendix E of the final report.
