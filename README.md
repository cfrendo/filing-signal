# Filing Signal

Filing Signal is a research dashboard for U.S. House Periodic Transaction Reports and SEC Form 4 purchases and sales. It shows trade dates, filing dates, reported values and original disclosures. Open the dashboard at [Filing Signal](https://cfrendo.github.io/filing-signal/).

## Updates

The [GitHub Actions workflow](https://github.com/cfrendo/filing-signal/actions/workflows/pages.yml) checks official sources daily at 11:37 UTC. A successful refresh preserves the checked-through date for each source and publishes the updated snapshot to GitHub Pages. An unsuccessful source keeps its own previous snapshot and checkpoint. If both sources are unavailable, the current publication stays in service.

The feed keeps a 45-calendar-day window for each source once that source has been refreshed. The first SEC refresh starts with the latest completed filing day. Later runs resume from the recorded checkpoint and reuse recently reviewed accession numbers. It can take several scheduled runs to catch up from a long interruption. Use **Run workflow** to refresh on demand. A deployment after a code push uses the stored snapshot.

The House importer reads the Clerk’s annual index and text-based PTRs, retaining identifiable stock purchases and sales. It skips scanned or unrecognized rows and excludes amendments. The SEC importer covers nonderivative Form 4 purchases and dispositions coded as sales, excludes Form 4/A amendments, and combines matching transaction lots. Configure a monitored contact as the repository's `SEC_CONTACT_EMAIL` Actions secret before running SEC imports. The address identifies the automated client to EDGAR and is kept out of the published site.

The snapshot is a research feed with incomplete coverage. Use the original filing for authoritative details.

## Run locally

Serve the static files with `python3 -m http.server 8000 --directory dist`. Open the locally served URL in a browser. No JavaScript build step is required.

To run the filing importer locally, use Python 3.9 or newer and install Poppler's `pdftotext`. Run `python3 scripts/refresh_filings.py`. Set the `SEC_CONTACT_EMAIL` environment variable before making SEC requests, or pass `--source congress` to refresh House filings only.
