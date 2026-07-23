"""Build the code-native default layout module from an approved project file."""

from __future__ import annotations

import argparse
import pprint
import sys
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent.parent
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from project_io import load_project


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    project = load_project(args.source)
    embedded = {
        "pages": project.get("pages", {}),
        "wire_routes": project.get("wire_routes", {}),
        "zoom_percent": project.get("zoom_percent", 100),
    }
    module = (
        '"""Code-native default block and wire layout. Generated; do not edit by hand."""\n\n'
        f"EMBEDDED_LAYOUT = {pprint.pformat(embedded, width=100, sort_dicts=True)}\n"
    )
    args.destination.write_text(module, encoding="utf-8")
    print(f"Embedded {sum(len(v) for v in embedded['pages'].values())} blocks")


if __name__ == "__main__":
    main()
