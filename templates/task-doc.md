# <task-id>: <title>

Written before the build, for a person who has not seen this project. Plain words, short sentences; define a term the first time you use it. No secrets, no telemetry, no copied source material.

## What this Task does and why
Two or three sentences: the outcome for whoever uses it, and the problem it removes.

## Architecture
- **Pieces touched:** each file or module, one line on its job after this Task.
- **Data shapes:** the main types or records, their fields and who creates them.
- **Interfaces:** commands, functions or endpoints other code calls, with their inputs and outputs.
- **Diagram:**

```mermaid
flowchart LR
  A[input] --> B[this Task's component] --> C[output]
```

## Process
1. **Build:** tier and builder, and why that tier.
2. **Test seam:** the test written first and what it proves.
3. **Review and verify:** reviewer families, the verifier's checks, the CI gate.
4. **Merge and after:** what changes on main; how to undo it if it goes wrong.
5. **Roles and skills:** role names and skill names with their match labels (no skill text).

## Risks and open questions
Each risk with how the Task detects it. Open questions with the default taken.

## Done means
The acceptance criteria, as checks a person can run.
