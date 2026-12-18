"""Publish a complete JSON artifact on the destination filesystem."""

import json
import tempfile
from pathlib import Path


def write_json(path: Path, payload) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".staging-", delete=False,
                                     mode="w", encoding="utf-8") as stream:
        temporary = Path(stream.name)
        try:
            json.dump(payload, stream, ensure_ascii=False, indent=2)
            stream.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
