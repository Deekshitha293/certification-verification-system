# Real-certificate samples (not committed)

All committed tests use **synthetic** certificates and **mocked** issuer responses. The NPTEL and
Coursera checks have not been validated against live issuer pages yet. To validate them:

1. Get written consent from the certificate owners, or use your own certificates.
2. Put the files in `tests/fixtures/private/` (this folder is git-ignored; never commit real student
   data). Examples:
   * `nptel-genuine.pdf`: an unmodified NPTEL / SWAYAM certificate, plus its QR/link target
   * `coursera-genuine.pdf`, and its `coursera.org/verify/...` link
3. Run a single check in the app (*Check one certificate*) on a computer with normal internet access.
   Then open *Advanced details* and note the following:
   * the issuer response status
   * the URL fetched
   * whether it returned a PDF, an image or an HTML page
4. If genuine certificates come back **Genuine** and an edited copy comes back **Needs review** or
   **Fake** for the right reason, the platform can be marked validated:
   * set `validated=True` for it in `certverify/links.py`
   * for NPTEL, also set `VALIDATED_LIVE = True` in `certverify/platforms/nptel.py`
   * add a regression test that uses a **redacted or synthetic** copy of the observed response
     format

Until then, the app routes uncertain NPTEL and Coursera results to **Needs review**, never **Fake**.
