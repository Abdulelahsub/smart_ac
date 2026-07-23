"""Merge a saved visual layout into the current default logic definition."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

APP_ROOT = Path(__file__).resolve().parent.parent
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from logic_model import BlockKind, LogicModel
from project_io import load_project, save_project_atomic


def current_payload(
    source: dict[str, Any], model: LogicModel | None = None,
) -> dict[str, Any]:
    model = model or LogicModel()
    pages: dict[str, list[dict[str, Any]]] = {}
    for page, blocks in model.blocks_by_page.items():
        pages[page] = [
            {
                "block_id": block.block_id,
                "x": block.x,
                "y": block.y,
                "w": block.w,
                "h": block.h,
                "display_inputs": model.visual_inputs(block),
            }
            for block in blocks
        ]
    return {
        "version": 5,
        "current_page": (
            source.get("current_page")
            if source.get("current_page") in pages
            else "Calculations"
        ),
        "simulation_speed": source.get("simulation_speed", 10.0),
        "zoom_percent": source.get("zoom_percent", 100),
        "logic_definition": model.export_definition(),
        "pages": pages,
        "wire_routes": {},
    }


def merge_layout(source: dict[str, Any]) -> tuple[dict[str, Any], int, int]:
    model = LogicModel()
    source_pages = source.get("pages", {})
    source_definition = source.get("logic_definition", {})
    source_logic_pages = (
        source_definition.get("pages", {})
        if isinstance(source_definition, dict) else {}
    )
    applied = 0

    for page, target_blocks in model.blocks_by_page.items():
        saved_by_id = {
            item.get("block_id"): item
            for item in source_pages.get(page, [])
            if isinstance(item, dict)
        }
        saved_logic_by_id = {
            item.get("block_id"): item
            for item in source_logic_pages.get(page, [])
            if isinstance(item, dict)
        }
        for block in target_blocks:
            saved = saved_by_id.get(block.block_id)
            if saved is None:
                continue

            # FLAG ids changed as the complete one-output/one-wire reference
            # network was introduced.  Reuse an old FLAG coordinate only when
            # that id still represents the same source tag.  Semantic blocks
            # always keep the user's saved position.
            if block.kind == BlockKind.FLAG:
                old_logic = saved_logic_by_id.get(block.block_id)
                if (
                    old_logic is None
                    or old_logic.get("kind") != BlockKind.FLAG.value
                    or old_logic.get("parameter") != block.parameter
                ):
                    continue

            for key in ("x", "y", "w", "h"):
                if isinstance(saved.get(key), (int, float)):
                    value = int(saved[key])
                    if key in {"w", "h"}:
                        value = max(70 if key == "w" else 40, value)
                    setattr(block, key, value)
            display_inputs = saved.get("display_inputs")
            if (
                isinstance(display_inputs, list)
                and sorted(display_inputs) == sorted(block.inputs)
            ):
                block.display_inputs = list(display_inputs)
            applied += 1

    # Preserve the layout wholesale, but repair any FLAG that still collides
    # after old positions have been applied.  This method never moves a real
    # input, output, formula, timer, latch, selector, or arithmetic block.
    model.resolve_FLAG_layout_overlaps()
    target = current_payload(source, model)

    # Keep a manual route only if its page, destination block, and signal still
    # exist on that same page. Routes for blocks moved to another page are not
    # migrated.
    valid_connections: set[str] = set()
    for page, blocks in model.blocks_by_page.items():
        for block in blocks:
            visual_inputs = model.visual_inputs(block)
            for index, signal_name in enumerate(visual_inputs):
                occurrence = sum(
                    1 for existing in visual_inputs[: index + 1]
                    if existing == signal_name
                ) - 1
                valid_connections.add(
                    f"{page}|{block.block_id}|{signal_name}|{occurrence}"
                )

    migrated_routes = {
        connection_id: points
        for connection_id, points in source.get("wire_routes", {}).items()
        if connection_id in valid_connections
    }
    target["wire_routes"] = migrated_routes
    return target, applied, len(migrated_routes)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    payload, block_count, route_count = merge_layout(load_project(args.source))
    # Migration is normally written to a distinct destination file, so no
    # backup directory is required and the source remains untouched.
    save_project_atomic(args.destination, payload, backup=False)
    print(f"Migrated {block_count} block layouts and {route_count} wire routes")


if __name__ == "__main__":
    main()
