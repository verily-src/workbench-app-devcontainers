# Design tokens and ECharts theme

The dashboard design standard (v0.3) as code. Ticket: ONEVERILY-166890, epic ONEVERILY-159968.
Standard: https://docs.google.com/document/d/1Gkn-MfcpWJX7v5sL0i0YgpDx5kpUsrQTFPjJruq2Ccg/edit

The tokens are the source of truth. Figma components follow later.

## Files

| File | What it is |
|---|---|
| `design-tokens/tokens.json` | **The only file to edit.** Every color, type style, spacing step, radius and chart default, with where each value came from |
| `tools/build_tokens.py` | Builds the two files below from `tokens.json` |
| `static/tokens.css` | Generated. CSS variables (`--dt-*`) and type classes (`.dt-title`, `.dt-body`, ...) |
| `static/echarts-theme.js` | Generated. ECharts theme `verily`, and `window.VerilyTheme` with the palettes and helpers |
| `tools/check_tokens.py` | Checks the generated files are current and runs the palette validator |
| `tools/validate_palette.js` | The dataviz skill's validator (needs Node) |
| `design-tokens/preview.html` | Renders every token and three sample charts. Serve the folder (`python3 -m http.server`) and open it |

## Use

```html
<link rel="stylesheet" href="tokens.css">
<script src="echarts.min.js"></script>
<script src="echarts-theme.js"></script>   <!-- registers the theme if echarts is already loaded -->
<body class="dt-page">
<script>
  const chart = echarts.init(el, 'verily');
  // series keep a color by name, never by position, and Other is always the gray
  series.map((s, i) => ({ ...s, color: VerilyTheme.colorFor(s.name, i) }));
</script>
```

The same two files work in a Flask page, a static HTML build and a shareable app. They need no server.

## Change a value

1. Edit `design-tokens/tokens.json`.
2. `python tools/build_tokens.py`
3. `python tools/check_tokens.py`

Each token has a `source`: `mock` (read from the revised Figma mock), `doc` (agreed in the standard), `proposed`
(ours, not yet confirmed by UX) or `open` (an open question in ONEVERILY-166880). An open value is a single token, or
an alias, so UX's answer changes one line:

| Open question (166880) | Token to change |
|---|---|
| Accent: teal or blue | `color.accent.ui`, `color.accent.data` (aliases) |
| Line series colors | `color.data.series.1` to `4` |
| Gray for Other | `color.data.other` |
| Map scale and hue | `color.data.sequential.1` to `4` |
| Status chip colors | `color.status.*` (green values are ours; the mock has none) |

## Validation (2026-12-21)

Run with `python tools/check_tokens.py`.

- **Series, four colors (#1a73e8, #1caf7a, #eda201, #493aa6):** passes lightness band, chroma floor, color-blind
  separation (worst adjacent pair 9.2, target 8) and the normal-vision floor (22.9). Green and amber are below 3:1 on
  white (2.81 and 2.15), so a series in those colors needs a legend or direct label, as the standard already requires.
- **Sequential ramp (#669df6, #1a73e8, #185abc, #0d3c8a):** passes as an ordinal ramp (steady lightness, one hue,
  light end 2.72:1).
- **Other (#9aa0a6) and no data (#D0D5DB):** neutral grays by design, so they are not run through the categorical
  chroma check. Both are decoration only and need a legend entry.
- **For reference, the revised mock's blue, orange and olive lines** (hex estimated by eye, not read from the file)
  fail color-blind separation (orange and olive, 2.5) and the normal-vision floor (14.0). This is the evidence for
  open question 2.

## Known gaps

- **Series 5 and 6 are not defined.** The standard allows six series; only four colors are agreed. Beyond four plus
  Other, group the remainder as Other.
- **Fonts are not bundled.** Inter and Poppins must be loaded by the page. A static HTML build should embed them.
- **Status "low" (green) is proposed**, since the mock's variables have no green.
- **Section header letter spacing:** the mock has 1px; the tokens use 0 until UX confirms.
- **The map theme sets the colors only.** Zoom to counties and plants, and the plant toggle, belong to the component
  library ticket (ONEVERILY-166892).
