# MERGE-NOTES — `rebuild/cohesive-opus` vs `main` (veraldar-site)

Branch cut from `main` at `a927320`. Static site, still static. Not pushed.

## Diverges hard

| file | change | merge hint |
|---|---|---|
| `index.html` | **replaced**: the cohesive-2 brand surface (wordmark, 3-world switch, world-tree lead, governed tree, three names + ascii diagram, products, bifrost wearing the brand, footer). | If main kept iterating on the old world-tree page, those edits now belong in `world-tree.html`. |
| `world-tree.html` | **new path** for the previous `index.html` (realm weights, negotiation, trend overlay). Logic unchanged; added a home link, `@font-face`, page title. | Any link that pointed at `/` for the realm view should point at `/world-tree.html`. |
| `fonts/commit-mono-400-regular.woff` | new — served file (cacheable) instead of a base64 blob. | |

## Public contract — untouched

`theme.json`, `tokens.css`, `realms.json`, `icon.svg`, `theme-assets/`,
`apple-touch-icon.png`, `pipeline/` are byte-identical to main. The new page
links `tokens.css` (aether) and scopes terminus/drift as overrides in-page,
so consumers of `tokens.css` see no change.

## Behavior notes

- The world-tree lead ships the locked copy `terminus leads · 30.7%`; once
  `realms.json` carries non-seed weights (`window` not starting with `seed`),
  the line follows the live leader.
- The world choice is stored in `localStorage['veraldar-theme']` and applied
  before first paint.
- Install command uses the real repo (`veraldar/yggdrasil-bifrost`); the
  design mock said `veraldar/bifrost`.
