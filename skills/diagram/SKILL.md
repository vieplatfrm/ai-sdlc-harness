---
name: diagram
description: Draw a spec diagram in the configured notation (Excalidraw by default), render it to SVG, stamp it, and link it from the spec. Never use Mermaid.
---
# Diagrams (plan section 8)

1. Draw the source in your role's diagram folder: `specs/<pbi>/diagrams/<role>-<name>.excalidraw`
   (or `.html` for diagram-design). Use the upstream excalidraw skill pinned by the harness.
2. Render it to `<same name>.svg` next to the source. Look at the render. Fix overlaps and unreadable text.
   Stop after 3 render tries; then write `N/A: <reason>` for that view and an Open Question.
3. Stamp the SVG with the hash of its source:
   `python3 "$HARNESS_HOME/harness/diagrams/stamp_svg.py" specs/<pbi>/diagrams/<role>-<name>.excalidraw`
4. Link the SVG from the spec: `![Logical view](diagrams/sa-logical.svg)`.

Rules: no Mermaid blocks. No image URLs. One diagram per view. The validator fails an SVG older than its source.
