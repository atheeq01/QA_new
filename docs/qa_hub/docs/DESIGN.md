# Visual design
Open the pages in `design/` in a browser (NewRun, Review, Results, Chat; each has a Dark version).

| Token | Light | Dark |
|---|---|---|
| Background | #faf9f5 | #262624 |
| Left menu | #f0eee6 | #1f1e1d |
| Card | #ffffff | #30302e |
| Text | #141413 | #faf9f5 |
| Muted text | #5e5d59 | #c2c0b6 |
| Border | #d9d7cd | #4a4945 |
| Accent | #a8502f | #e08a68 |
| Text on accent | #ffffff | #1f1e1d |
| Pass | #1f5fad | #8ab8f0 |
| Fail | #a13d00 | #ffb080 |

- Fonts: Inter for text, Source Serif 4 for headings, system fallbacks.
- Layout: left menu 220 to 260 px, one centred column up to 760 px.
- Cards: 1 px border, 14 px corners. Buttons: 10 px corners, at least 44 px high. One accent button per group.
- Always write PASS, FAIL or BLOCKED as words, not colour alone.
- Failure view order: what happened, expected, observed, API call, log, screenshot, possible cause, the user's decision.
