# Diagrams: Excalidraw

## Rule
- Draw each diagram as `specs/<pbi>/diagrams/<role>-<name>.excalidraw` with the excalidraw skill.
- Render it to SVG next to the source. Look at the render and fix it, in a loop of 3 tries or fewer.
- Stamp the SVG: `python harness/diagrams/stamp_svg.py <source>`.
- Link the SVG from the spec: `![Logical view](diagrams/sa-logical.svg)`. Never use Mermaid.

## Template link
Any template section that shows an image link.

## Hard check
`diagrams` validator: no Mermaid, linked SVG exists, every source has an SVG, the SVG stamp matches the source hash.

## Source
coleam00/excalidraw-diagram-skill, installed upstream at a pinned commit SHA (D19).
