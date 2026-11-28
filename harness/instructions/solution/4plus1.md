# 4+1 view model

## Rule
- The Scenarios view is required. It refers to the REQ-nn that drive the design.
- Logical, Development, Process and Physical views: give a diagram, or `N/A: <reason>`.
- Each view: 15 lines or fewer of text. Let the diagram carry the structure.
- Read the codebase before you design (`codebase-survey` skill). Reuse what exists.

## Template link
`templates/solution-4plus1.md`

## Hard check
`views` validator: Scenarios view present, not N/A, refers to REQ. Each other view has an SVG diagram or N/A. `diagrams` validator.

## Source
Philippe Kruchten, "The 4+1 View Model of Architecture" (IEEE Software, 1995).
