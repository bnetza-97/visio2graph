"""Where the browser for the review-page tests is: $V2G_CHROME, an installed Chrome/Chromium, or the one that
`playwright install chromium` downloaded. None if there is none (the browser tests are then skipped)."""
import glob
import os

CHROME = next((p for p in [os.environ.get("V2G_CHROME", ""), "/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser"]
               + sorted(glob.glob(os.path.expanduser("~/.cache/ms-playwright/chromium-*/chrome-linux*/chrome")), reverse=True)
               if p and os.path.isfile(p)), None)
