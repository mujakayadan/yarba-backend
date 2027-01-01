# Typst PDF templates

Run `uv sync --frozen` to install the compiler and test dependencies. The container includes DejaVu Sans. Local sans-serif layouts also support Arial and Liberation Sans. Font availability can affect pagination.

| Document | Style IDs | Default |
| --- | --- | --- |
| Résumé | classic, editorial, minimal, modern, academic | classic |
| Cover letter | standard, editorial, minimal, modern | standard |

The template endpoints list IDs from [the renderer](../core/typst/renderer.py). An explicit choice takes priority over the document template and profile preference. Unknown IDs use the document default.

## Editing layouts

- [theme.typ](../templates/typst/theme.typ) defines fonts, colors and the shared contact header with embedded vector icons and selectable text. Register new styles in the renderer and define their appearance here.
- [resume.typ](../templates/typst/resume.typ) renders enabled sections in order. The supported layouts are `summary`, `grouped_tags`, `timeline` and `bullets`. Education timelines display coursework together and omit its label for degrees without courses. Project titles have a separator only when details follow. The body links printed DOI identifiers through `https://doi.org/` and recognizes plain HTTP and HTTPS URLs. Long dashes render as hyphens. Compact density reduces margins and spacing. Typst measures each entry at the current text width and moves the full entry to a fresh page when needed. Only entries taller than a printable page can flow across pages. These group the first and last pairs of bullets to avoid isolated lines. The fitter saves the spacious setting or an intermediate compression fraction (0.25, 0.5 or 0.75) in the selected content snapshot. Compact layouts apply that fraction of the reduction in margins and spacing, or the full reduction when no fraction is set. Body type size stays constant during compression. A saved `relaxed_page` value of 1 or 2 gives entries on that page extra line and block spacing. Regeneration clears these layout choices before fitting the new content.
- [cover_letter.typ](../templates/typst/cover_letter.typ) renders the recipient, date, body paragraphs, closing and applicant name.

The worker receives UTF-8 JSON on standard input. Templates decode `sys.inputs.document` and display strings directly. Keep template paths fixed and treat every document field as data. Only HTTP and HTTPS web links are emitted. Email and phone links use fixed schemes.

Run `uv run pytest tests/core/test_typst_renderer.py tests/core/test_resume_page_fit.py` to check compiled text, page density and pagination.
