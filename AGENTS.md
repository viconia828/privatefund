# Project Instructions

These instructions are shared by every machine that works on this repository.
Keep this file portable: do not put machine-specific absolute Python paths,
user names, token locations, proxy settings, or local dependency directories
here.

If `AGENTS.local.md` exists in the repository root, read it after this file.
That file is for machine-specific runtime, proxy, credential, and sandbox notes.
It should stay small and should not be used for project policy.

## Project Identity

This repository is a public-data scraper for private-fund due diligence.
The workflow is:

- keep the public source catalog under `config/`
- run a local Python scraper from `run_scraper.bat` or the command line
- query by private fund manager name, abbreviation, registration number, or
  unified social credit code
- save each run under `outputs/` with structured JSON, CSV, HTML summary, and
  raw response files where available

Prefer small, source-specific adapters over one large scraper. Put source
metadata in configuration and source behavior in code. Do not hard-code local
machine paths.

## Session Start

When starting work:

1. Check repository state with `git status --short --branch` if this directory
   is a Git repository.
2. Read `AGENTS.local.md` if it exists.
3. Preserve existing run outputs and investigation artifacts. Use a new
   timestamped output directory for every new evidence chain.
4. If Chinese terminal output appears garbled, re-read with explicit UTF-8
   before drawing conclusions.

## Python Runtime And Dependencies

Use the Python runtime that already works on the current machine. Do not create
a new virtual environment, install packages, or switch runtimes unless the user
explicitly asks.

The main scraper should remain usable with the Python standard library. If a
future adapter truly needs a third-party package, document that dependency in
the README and keep the fallback behavior clear.

Do not casually stop Python processes that were not started by the current work
turn. Before killing a Python process, identify whether it belongs to the
current agent task; leave user-launched, other-agent, or unknown-origin Python
processes running unless the user explicitly asks otherwise.

## Chinese Text And Encoding

This repository contains Chinese filenames, Markdown, CSV, JSON, and HTML
outputs. Treat mojibake as an encoding/display issue first, not as file
corruption.

On Windows PowerShell, prefer:

```powershell
Get-Content <path> -Encoding UTF8
```

For Git output with Chinese paths, prefer:

```powershell
git -c core.quotepath=false status --short
```

CSV files intended for Excel should be written as UTF-8 with BOM (`utf-8-sig`).
JSON, Markdown, and HTML should be written as UTF-8.

## Public Data And Scraping Conduct

Use official public sources first. Keep these principles explicit in code and
reports:

- Do not bypass CAPTCHA, login walls, paywalls, or access controls.
- Keep request rates conservative and add delays between repeated requests.
- Record source URLs, fetch time, request outcome, and raw snippets whenever
  practical.
- Treat scraped hits as candidates. The final compliance conclusion requires
  human review of the original notice, date, subject identity, business
  relevance, and measure type.
- When a site is dynamic, blocked, or unsuitable for automated scraping, record
  the manual review entry instead of silently dropping the source.

## Output And Evidence

Each run should write to a new directory under `outputs/`, using a timestamp and
safe query label. Do not overwrite a prior run unless the user explicitly asks.

Useful run artifacts include:

- `results.json` for complete structured data
- `results.csv` for Excel review
- `summary.html` for quick local reading
- `raw/` for fetched HTML or JSON response bodies

Generated outputs are local evidence, not source-of-truth data. The report
should preserve links to original public pages so reviewers can verify.

## Testing And Verification

Scale verification to the risk of the change.

- For parser or output-format changes, run a no-network smoke test where
  possible.
- For source adapter changes, run a small live query if network access is
  available and note any blocked or timed-out sources.
- For `.bat` changes, verify that the command reaches the Python entry point on
  Windows.

Record any test that could not be run and why.
