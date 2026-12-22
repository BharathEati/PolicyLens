# PolicyLens

A local-first policy comparison and impact-review workspace. Built with Python, FastAPI, HTML, CSS and vanilla JavaScript. No account or frontend build step is required.

[Check out releases page and install the latest version/release...](https://github.com/BharathEati/PolicyLens/releases/tag/v1.0.0)

## Run on Windows
1. Install Python 3.10 or newer.
2. Double-click `install.bat` once.
3. Double-click `start.bat` to open PolicyLens at http://127.0.0.1:8000.

## Run on macOS / Linux
```bash
chmod +x install.sh start.sh
./install.sh
./start.sh
```

## Included
- Upload 2–3 PDF, DOCX or TXT policy files (20 MB each).
- Sequential and common-baseline comparison for three versions.
- Clause extraction, matching, additions, deletions, modifications, semantic wording changes, renumbering and uncertain-match flags.
- Impact categories, severity signals, confidence estimates and stakeholder groups.
- Dashboard summary, distribution charts, significant changes, clause-level side-by-side evidence, filters and possible cross-clause links.
- Editable executive summary, impact explanations, severity and reviewer notes.
- Sample scholarship-policy analysis.
- CSV and Excel exports; print / Save as PDF.
- Optional OCR fallback for scanned PDFs when Tesseract OCR is installed.

## Important limitations
The included analysis engine is deterministic and heuristic-based. It does not call an LLM or claim to produce AI-verified conclusions. Semantic wording changes are identified using text similarity, not a transformer embedding model. Stakeholder mapping, impact explanations, severity and cross-clause links are rule-based suggestions. OCR requires a separate Tesseract installation and may need language packs. Always review uncertain matches and source clauses; PolicyLens is decision support, not legal advice.

## Privacy
The application processes uploads in memory for each request and does not provide user accounts or a persistent document store. Keep the app bound to localhost unless you deliberately configure a secure deployment.
