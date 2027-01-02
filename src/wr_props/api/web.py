"""Serves the built React files next to the API."""

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse

# Scripts and data come from the app itself, and no other site can frame it.
POLICY = (
    "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
    "frame-ancestors 'none'"
)


def add_pages(app: FastAPI, web_dir: Path) -> None:
    """Serve the files in ``web_dir``. Call this last, because it answers every other path."""
    root = web_dir.resolve()

    @app.get("/{path:path}", include_in_schema=False)
    def page(path: str) -> FileResponse:
        """Return a file, or the page itself for an address that React handles."""
        if path == "api" or path.startswith("api/"):
            raise HTTPException(404, "Not Found")
        file = (root / path).resolve()
        if file.is_relative_to(root) and file.is_file() and file.name != "index.html":
            # Vite puts a hash of the content in the names of these files.
            lasting = path.startswith("assets/")
            cache = "public, max-age=31536000, immutable" if lasting else "no-cache"
            return FileResponse(file, headers={"Cache-Control": cache})
        if path.startswith("assets/"):
            raise HTTPException(404, "Not Found")
        # Checked on every visit, so a new release shows up at once.
        headers = {"Cache-Control": "no-cache", "Content-Security-Policy": POLICY}
        return FileResponse(root / "index.html", headers=headers)
