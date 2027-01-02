"""Write the API's schema to web/openapi.json. ``npm run types`` turns it into TypeScript."""

import json
from pathlib import Path

from fastapi import FastAPI

from wr_props.api.routes import router

TARGET = Path(__file__).parents[1] / "web" / "openapi.json"


def main() -> None:
    app = FastAPI(title="WR Reception O/U")
    app.include_router(router)
    text = json.dumps(app.openapi(), indent=2) + "\n"
    TARGET.write_text(text, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
