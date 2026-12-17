// Harness guard for OpenCode. Copied into the run's isolated OpenCode config folder as
// `plugins/harness-guard.js`. Before OpenCode runs a tool, it asks `harness/hooks/guard.py`
// (the same path, git, secret and network guards as the Claude Code PreToolUse hook).
// A denied tool throws, so OpenCode does not run it.
//
// OpenCode 2 loads the default `{ id, setup }` object and calls the tool hook. OpenCode 1
// loads the `server()` function (1.18.29 and later). Both send the same payload to the guard.
import { spawnSync } from "node:child_process"

function decide(tool, input, sessionID, cwd) {
  const home = process.env.HARNESS_HOME
  if (!home) return
  const payload = JSON.stringify({
    provider: "opencode",
    tool,
    tool_input: input || {},
    session_id: sessionID || null,
    cwd: cwd || process.cwd(),
  })
  const python = process.env.HARNESS_PYTHON || "python3"
  const res = spawnSync(python, [`${home}/harness/hooks/guard.py`], {
    input: payload,
    encoding: "utf8",
    env: process.env,
  })
  if (res.error) throw new Error(`[harness] guard failed: ${res.error.message}`)
  let decision = null
  try {
    decision = JSON.parse((res.stdout || "").trim())
  } catch {
    decision = null
  }
  if (!decision) throw new Error("[harness] guard returned no decision")
  if (decision.decision === "deny") {
    throw new Error(`[harness] ${decision.reason || "blocked by the harness guard"}`)
  }
}

export default {
  id: "harness-guard",
  async setup(ctx) {
    await ctx.tool.hook("execute.before", (event) => {
      decide(event.tool, event.input, event.sessionID, process.cwd())
    })
  },
  async server() {
    return {
      "tool.execute.before": async (input, output) => {
        decide(input.tool, output.args, input.sessionID, process.cwd())
      },
    }
  },
}
