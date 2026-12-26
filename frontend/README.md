# Offline report frontend

Edit the HTML in [src/pages](src/pages), reusable case markup in [src/components](src/components) and matching styles in [src/styles](src/styles). Each page has a CSS file with the same base name.

The Python renderer embeds the CSS into the output HTML. Templates use named Python format fields. Escape all text from a test or page before inserting it. Only generated HTML fragments and local CSS should be passed through unchanged.

Run `python -m validation.evaluation.benchmark` from the project root and open the new `runs/benchmark/<timestamp>/index.html` to preview both page types. No web server is needed to view the results.

The dashboard uses [dashboard.html](src/pages/dashboard.html), [dashboard.css](src/styles/dashboard.css) and [dashboard.js](src/dashboard.js). Run `python -m backend.app.dashboard` to embed all three into the local history page. Keep source and case data in the JSON block and render it with text nodes.
