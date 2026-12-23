"""Write the mobile API's OpenAPI schema to mobile/openapi.json. CI fails if the two differ."""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.api import openapi_schema  # noqa: E402

target = ROOT / "mobile" / "openapi.json"
target.write_text(json.dumps(openapi_schema(), indent=2) + "\n", encoding="utf-8", newline="\n")
