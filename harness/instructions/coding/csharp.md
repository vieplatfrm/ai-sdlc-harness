# C# conventions

## Rule
- Follow `.editorconfig` and the Roslyn analyzers in the code repo. The code repo config wins (D13).
- Enable nullable reference types. Use async all the way. No `.Result` or `.Wait()`.
- Write Reqnroll step bindings for the Gherkin scenarios.

## Template link
None.

## Hard check
`dotnet format --verify-no-changes` and the analyzers (`lint` validator). PostToolUse runs the formatter on changed files.

## Source
.NET coding conventions, Roslyn analyzers.
