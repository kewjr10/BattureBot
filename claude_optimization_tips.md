# Claude Code Optimization Tips
*Compiled from r/ClaudeAI, r/ClaudeCode, community blogs, and GitHub repos — May 2026*

---

## Table of Contents
1. [CLAUDE.md Patterns That Work](#1-claudemd-patterns-that-work)
2. [Settings & Config Changes](#2-settings--config-changes)
3. [Hooks & Automation](#3-hooks--automation)
4. [Slash Commands & Keyboard Shortcuts](#4-slash-commands--keyboard-shortcuts)
5. [Prompt Patterns That Work](#5-prompt-patterns-that-work)
6. [Subagents & Multi-Agent Workflows](#6-subagents--multi-agent-workflows)
7. [Token & Context Optimization](#7-token--context-optimization)
8. [Recommended MCP Servers](#8-recommended-mcp-servers)
9. [GitHub Repos Worth Bookmarking](#9-github-repos-worth-bookmarking)
10. [Usage Monitor Tools](#10-usage-monitor-tools)

---

## 1. CLAUDE.md Patterns That Work

### Keep it under 200 lines
CLAUDE.md loads before any code is read. A 5,000-token CLAUDE.md costs 5,000 tokens before you type a word. The community has converged on 20–30 lines to start; add rules only when Claude makes a recurring mistake. There are roughly 150–200 instruction "slots" before compliance drops off — and the system prompt already uses ~50.

**The litmus test for every line:** Would Claude make a mistake *without* this? If Claude already does it correctly on its own, the line is noise.

### Community-consensus CLAUDE.md structure
```markdown
## Commands
- Build: `npm run build`
- Test: `npm test`
- Lint: `npm run lint`

## Architecture
- [Brief description of project structure and key patterns]
- [Tech stack, key files, entry points]

## Conventions
- [Naming conventions, import order, file organization]

## Guard Rails
- Never modify migration files directly
- Always run tests before committing
- [Other "never do X" rules learned from past mistakes]

## Context
- [DB schema location, API contracts, env setup notes]
```

### Use hierarchical CLAUDE.md files
CLAUDE.md files can exist at multiple directory levels. Claude prioritizes the most specific file. Put project-wide rules in the root, then add directory-specific context in subdirectories like `src/api/CLAUDE.md` or `src/components/CLAUDE.md`. This keeps each file short and relevant.

### Use `.claude/rules/` for conditional rules
Place markdown files in `.claude/rules/` with frontmatter to load rules only when Claude touches specific files:
```yaml
---
paths:
  - "**/*.ts"
---
Prefer interfaces over types. Never use `any`.
```
TypeScript rules load only when Claude reads `.ts` files. Go rules only when it reads `.go` files.

### Use `@imports` instead of stuffing everything in CLAUDE.md
Reference external docs without bloating the main file:
```
@docs/git-instructions.md
@README.md
@package.json
```
Claude reads those files on demand. Think of it as "here's more context if you need it."

### After Claude makes a mistake, say: "Update your CLAUDE.md so this doesn't happen again"
Claude writes its own rule. Over time, CLAUDE.md becomes a living document of project-specific lessons. To keep it lean, use `@imports` to reference a separate `@docs/solutions.md` for patterns and fixes.

### Prompt Learning: optimize CLAUDE.md with data
Arize AI ran prompt optimization (reinforcement-learning-style) on Claude Code's system prompt and achieved **+5% on SWE-bench for general codegen and +11% for repo-specific tasks** — with no architecture changes, just better instructions. The approach: run Claude on a dataset, get LLM feedback on failures, use meta-prompting to update the rules, repeat. You can do a lightweight version of this manually: track recurring mistakes, add targeted rules, delete rules that stop being relevant.

---

## 2. Settings & Config Changes

### Set up the `cc` alias (most popular tip in community)
Add to your `~/.zshrc` or `~/.bashrc`:
```bash
alias cc='claude --dangerously-skip-permissions'
```
Skips every permission prompt. Only use once you understand what Claude Code can do to your codebase.

### Set `CLAUDE_CODE_SUBAGENT_MODEL` for cost control
Run the main session on Opus for complex reasoning; subagents run on Sonnet for focused tasks:
```bash
export CLAUDE_CODE_SUBAGENT_MODEL=claude-sonnet-4-6
```

### Control context compaction threshold
```bash
export CLAUDE_CODE_AUTO_COMPACT_WINDOW=70   # trigger at 70% full (default is higher)
export CLAUDE_AUTOCOMPACT_PCT_OVERRIDE=50   # for noisy workflows, compact at 50%
```
Compact sooner rather than later — degraded long sessions are slower than fresh ones.

### Extend to 1M token context window
Both Sonnet 4.6 and Opus 4.6 support 1M token context. Switch mid-session:
```
/model opus[1m]
/model sonnet[1m]
```
Start at 500K and work up if quality varies.

### Enable experimental agent teams
```bash
export CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1
```
Lets multiple agents communicate and coordinate on a shared task list.

### Use `--append-system-prompt` for project-specific boosts
Arize AI research showed that appending optimized instructions via `--append-system-prompt` (or CLAUDE.md) meaningfully improves code quality on benchmarks. If you have repo-specific conventions, injecting them this way is more reliable than hoping Claude infers them.

### `/config` — set your output style
```
/config
```
Options: Explanatory (step-by-step), Concise (brief/action-focused), Technical (precise, jargon-friendly). You can also create custom styles in `~/.claude/output-styles/`.

### Install LSP plugins for your language (highest ROI plugin)
LSP plugins give Claude automatic diagnostics after every file edit — type errors, missing imports, unused vars — and Claude fixes them before you notice:
```
/plugin install typescript-lsp@claude-plugins-official
/plugin install pyright-lsp@claude-plugins-official
/plugin install rust-analyzer-lsp@claude-plugins-official
/plugin install gopls-lsp@claude-plugins-official
```

---

## 3. Hooks & Automation

**Key principle:** CLAUDE.md is advisory (~80% compliance). Hooks are deterministic (100%). If something *must* happen every time, make it a hook.

All hooks go in `.claude/settings.json`. You can also tell Claude: *"Add a PostToolUse hook that auto-formats every file after you edit it"* and it'll write the JSON for you.

### Auto-format on every file edit (PostToolUse)
```json
{
  "hooks": {
    "PostToolUse": [
      {
        "matcher": "Edit|Write",
        "hooks": [
          {
            "type": "command",
            "command": "npx prettier --write \"$CLAUDE_FILE_PATH\" 2>/dev/null || true"
          }
        ]
      }
    ]
  }
}
```
The `|| true` prevents hook failures from blocking Claude. Chain `npx eslint --fix` as a second hook entry. Turn off editor format-on-save while Claude is active to avoid cache invalidation.

### Block destructive commands (PreToolUse)
```json
{
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "Bash",
        "type": "command",
        "command": "if echo \"$TOOL_INPUT\" | grep -qE 'rm -rf|drop table|truncate'; then echo 'BLOCKED: destructive command' >&2; exit 2; fi"
      }
    ]
  }
}
```
Exit code `2` = blocking error; stderr gets fed back to Claude as an error message.

### Play a sound when Claude finishes (Stop hook)
```json
{
  "hooks": {
    "Stop": [
      {
        "matcher": "*",
        "hooks": [
          {
            "type": "command",
            "command": "/usr/bin/afplay /System/Library/Sounds/Glass.aiff"
          }
        ]
      }
    ]
  }
}
```
On Linux: use `paplay` or `aplay`. Kick off a task, switch tabs, hear the ping when done.

### Preserve context across compaction (Notification hook)
Tell Claude: *"Set up a Notification hook that after compaction re-injects the current task, modified files list, and any hard constraints."*  
Good candidates for re-injection: current task description, list of modified files, constraints like "don't touch migration files."

### Allowlist safe commands to stop clicking "approve"
```
/permissions
```
Add trusted commands like `npm run lint`, `npm test` to the allowlist. You'll still get prompted for anything else.

### Hook exit codes
- `exit 0` — success, proceed
- `exit 2` — blocking error, stderr fed back to Claude
- Other exit codes — non-blocking warning

---

## 4. Slash Commands & Keyboard Shortcuts

### Built-in slash commands the community swears by
| Command | What it does |
|---------|--------------|
| `/compact` | Manually triggers context compaction |
| `/clear` | Fresh session — use between unrelated tasks |
| `/memory` | Save key context that persists across sessions |
| `/review` | Runs a code review |
| `/init` | Generates a starter CLAUDE.md for a project (then trim it in half) |
| `/loop 5m <prompt>` | Schedules a recurring background check (monitor deploys, CI, etc.) |
| `/btw` | Overlay for quick side questions — doesn't enter conversation history |
| `/branch` or `/fork` | Copy conversation at current point; try risky approach without losing original |
| `/sandbox` | OS-level isolation (Seatbelt on macOS, bubblewrap on Linux) |
| `/permissions` | Manage command allowlist |
| `/agents` | Browse and create custom subagent configs |
| `/voice` | Push-to-talk dictation (hold Space) |
| `/statusline` | Generate a live status bar script for your terminal |
| `/rename <name>` | Label the current session |
| `/color <color>` | Color-code the prompt bar (red/blue/green/yellow/purple/orange/pink/cyan) |

### Keyboard shortcuts
| Shortcut | What it does |
|----------|--------------|
| `Esc` | Stop Claude mid-action (keep context) |
| `Esc Esc` | Open rewind/checkpoint menu |
| `Shift+Tab` | Cycle permission modes: Normal → Auto-Accept → Plan |
| `Ctrl+S` | Stash your draft prompt, ask a quick question, draft restores |
| `Ctrl+B` | Background a long-running command; Claude keeps working |
| `Ctrl+G` | Edit a plan in your text editor before Claude executes |
| `!<command>` | Run bash inline (e.g., `!git status`); output lands in context |
| `@<filepath>` | Reference a file directly in your prompt |

### Custom slash command collections
- **Claude Command Suite** — 119+ professional commands for code review, security audits, architecture, features: [github.com/qdhenry/Claude-Command-Suite](https://github.com/qdhenry/Claude-Command-Suite)
- **Claude Sessions** — session tracking and documentation commands: [github.com/iannuttall/claude-sessions](https://github.com/iannuttall/claude-sessions)

---

## 5. Prompt Patterns That Work

### Give Claude a self-check feedback loop (2–3x quality improvement)
Don't just ask Claude to implement — tell it to verify:
```
Refactor the auth middleware to use JWT instead of session tokens.
Run the existing test suite after making changes.
Fix any failures before calling it done.
```
Claude runs tests, sees failures, and fixes them without you stepping in. Boris Cherny (Claude Code's creator) says this gives a 2–3x quality improvement.

### "ultrathink" keyword for hard problems
Add `ultrathink` to your prompt to set reasoning effort to high and trigger adaptive thinking on Opus 4.6:
```
ultrathink: design the database schema for multi-tenant billing
```
Use for architecture decisions, tricky debugging, multi-step reasoning. Skip it for simple tasks — it burns tokens.

### Paste raw error data, don't describe it
Instead of: *"Claude, I'm getting an auth error"*  
Do: paste the full stack trace, CI output, or error log and say *"fix"*

Your interpretation adds abstraction that loses the detail Claude needs. Pipe output directly:
```bash
npm test 2>&1 | claude "fix the failing tests"
cat error.log | claude "explain this error and suggest a fix"
```

### Let Claude interview you for complex specs
When you know what you want but not all the details:
```
I want to build [brief description]. Interview me in detail
using the AskUserQuestion tool. Ask about technical implementation,
edge cases, concerns, and tradeoffs. Don't ask obvious questions.
Keep interviewing until we've covered everything,
then write a complete spec to SPEC.md.
```
Then start a fresh session to execute with clean context and a complete spec.

### One Claude writes, another Claude reviews
Session A implements. Session B reviews from fresh context (no knowledge of implementation shortcuts). The reviewer challenges every decision. Same pattern works for TDD: Session A writes tests, Session B writes code to pass them.

### After 2 corrections on the same thing, start fresh
The context is now full of failed approaches that are *actively hurting* the next attempt. `/clear` and write a better starting prompt with what you learned. A clean session with a sharper prompt beats a degraded marathon every time.

### Ask about unfamiliar code with vague prompts
```
What would you improve in this file?
```
No need for precision when you want fresh eyes. Useful when onboarding onto an unfamiliar repo — Claude surfaces things you wouldn't think to ask about.

### Use Plan Mode for multi-file or unfamiliar changes
Toggle with `Shift+Tab`. The overhead (a few extra minutes) prevents Claude from spending 20 minutes confidently solving the wrong problem. Skip it for single-sentence-scope tasks.

### Conversational PR reviews beat one-shot reviews
Instead of: *"Review this PR"*  
Try: *"Walk me through the riskiest change in this PR"* → *"What would break if this runs concurrently?"* → *"Is the error handling consistent with the rest of the codebase?"*

Conversational reviews catch more issues. One-shot reviews flag style nits and miss architectural problems.

---

## 6. Subagents & Multi-Agent Workflows

### Delegate investigation to subagents to keep main context clean
```
Use subagents to figure out how the payment flow handles failed transactions.
```
A deep investigation can consume half your context before you write any code. Subagents keep that cost in a separate context window. Built-in types: `Explore` (Haiku, fast file search) and `Plan` (read-only analysis).

### tmux + multiple parallel Claude Code instances
Power users run 2–5 Claude Code instances in tmux panes. Each handles a different module or feature branch. Use `--worktree` so each agent works in an isolated git worktree:
```bash
claude --worktree feature-auth
claude --worktree feature-payments
```
Git worktrees let agents work in parallel without merge conflicts. This is described by the Claude Code team as one of the biggest productivity unlocks.

### Agent teams for coordinated multi-session work
```
Create an agent team with 3 teammates to refactor these modules in parallel.
```
Enable first: `export CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS=1`  
Start with 3–5 teammates, 5–6 tasks each. **Don't assign tasks that modify the same files** — two agents editing the same file causes overwrites. Start with research/review tasks before parallel implementation.

### Create custom subagents for recurring tasks
Save pre-configured agents in `.claude/agents/`. Examples: a `security-reviewer` agent with Opus and read-only tools, a `quick-search` agent with Haiku for speed. Set `isolation: worktree` for agents that need their own file system.

### Fan-out with `claude -p` for batch file operations
```bash
for file in $(cat files-to-migrate.txt); do
  claude -p "Migrate $file from class components to hooks" \
    --allowedTools "Edit,Bash(git commit *)" &
done
wait
```
Run with `&` for parallel throughput. Great for format conversions, import updates, repetitive migrations.

### Session management best practices (Reddit consensus)
- Short, focused sessions > long marathons
- Commit a checkpoint before starting autonomous work
- If Claude goes wrong, **rollback instead of fixing forward** — starting fresh has higher success rates
- Use `claude --continue` to resume most recent session; `claude --resume` for session picker
- `/rename` and `/color` your sessions when running multiple in parallel

---

## 7. Token & Context Optimization

### MCP Tool Search cuts context usage by ~95%
Claude Code's Tool Search feature defers MCP tool definitions — only loading schemas for tools it actually needs. Without it, connecting 4 MCP servers can burn 67,000 tokens before you type a word. With it, usage drops from ~51K to ~8.5K tokens for the same setup. Enable by default in recent versions.

### Pick 4–6 MCP servers max, not all of them
Three to six is the sweet spot. Day-one essentials: GitHub + one or two project-specific servers. Cursor's 40-tool ceiling fills up faster than you think (though Claude Code's Tool Search helps).

### Place rules in subdirectory CLAUDE.md files
Rules in `src/api/CLAUDE.md` only load when Claude edits files in that directory. Rules for languages you're not touching don't consume context.

### Guide compaction with explicit instructions
```
/compact focus on the API changes and the list of modified files
```
Or add standing instructions to CLAUDE.md: *"When compacting, preserve the full list of modified files and current test status."*

### Use CLI tools over MCP servers where possible
`gh` CLI (GitHub), `jq`, `curl` — more context-efficient than MCP servers because they don't load tool schemas. Teach Claude unknown CLIs on the fly:
```
Use 'sentry-cli --help' to learn about it, then find the most recent error in production.
```

### Use `@` file references to skip Claude's search phase
Instead of: *"Find the auth middleware and refactor it"*  
Use: *"`@src/auth/middleware.ts` has the session handling — refactor it to use JWT"*

Every search step costs tokens. Pointing Claude at the right file skips the search entirely.

### Long-session degradation: start fresh
After several auto-compactions, Claude slows down. Benchmark: 18 min for a task vs. 4.5 min doing the same thing via fresh session. Don't push through degraded sessions — commit your work, `/clear`, and start fresh.

---

## 8. Recommended MCP Servers

### Tier 1: Install these first

| Server | Why | Install |
|--------|-----|---------|
| **GitHub** | Read issues, review PRs, search repos, automate workflows — turns Claude from code generator into autonomous contributor | [modelcontextprotocol/servers/github](https://github.com/modelcontextprotocol/servers/tree/main/src/github) |
| **PostgreSQL** | Natural language DB queries; most real engineering problems involve both code and data | [modelcontextprotocol/servers/postgres](https://github.com/modelcontextprotocol/servers/tree/main/src/postgres) |
| **Playwright** | Browser automation for UI verification; 25+ tools; catches issues unit tests miss | [playwright MCP](https://playwright.dev/docs/mcp) |
| **Brave Search** | Web grounding without burning a separate API budget | [modelcontextprotocol/servers/brave-search](https://github.com/modelcontextprotocol/servers/tree/main/src/brave-search) |
| **Memory** | Knowledge graph-based persistent memory across sessions | [modelcontextprotocol/servers/memory](https://github.com/modelcontextprotocol/servers/tree/main/src/memory) |

### Tier 2: Add based on your stack

| Server | Use Case |
|--------|----------|
| **Figma MCP** | Design-to-code workflows; Claude reads layout, components, design tokens directly |
| **Slack MCP** | Read bug reports, thread context; bridge execution and communication |
| **Sentry MCP** | Error tracking, production issue analysis |
| **SQLite MCP** | Lightweight DB access for local dev |
| **Google Drive MCP** | File access and search |
| **Fetch MCP** | Web content fetching for LLM consumption |
| **Git MCP** | Git operations beyond basic commands |
| **Context7 MCP** | Semantic code search across millions of lines |

### Official vendor MCPs (launched 2026)
These are maintained by the companies themselves — better auth, better reliability than community alternatives:
- **Shopify** — manage store operations from Claude Code
- **Meta** — Facebook/Instagram ads management (launched April 2026)
- **Notion, Stripe, Cloudflare, Slack, Vercel** — all shipped official servers in 2026

### Browser automation options
- **Playwright MCP** — local browser automation, UI testing
- **Puppeteer MCP** — browser automation and web scraping

### Orchestrators / multi-agent tools
- **Claude Squad** — terminal app managing multiple Claude Code agents in separate workspaces: [github.com/smtg-ai/claude-squad](https://github.com/smtg-ai/claude-squad)
- **Claude Flow** — autonomous orchestration layer for write/edit/test/optimize cycles

---

## 9. GitHub Repos Worth Bookmarking

### Awesome lists / curated collections
| Repo | Description |
|------|-------------|
| [hesreallyhim/awesome-claude-code](https://github.com/hesreallyhim/awesome-claude-code) | The main curated list — skills, hooks, slash commands, agent orchestrators, plugins. Actively maintained with judgment (removes things that don't work). |
| [rohitg00/awesome-claude-code-toolkit](https://github.com/rohitg00/awesome-claude-code-toolkit) | 135 agents, 35 skills, 42 commands, 176+ plugins, 20 hooks, 15 rules, 7 templates, 14 MCP configs |
| [josix/awesome-claude-md](https://github.com/josix/awesome-claude-md) | Curated CLAUDE.md files and onboarding patterns from real public GitHub projects |
| [abhishekray07/claude-md-templates](https://github.com/abhishekray07/claude-md-templates) | Real CLAUDE.md files from HumanLayer, Cloudflare, community repos |
| [wong2/awesome-mcp-servers](https://github.com/wong2/awesome-mcp-servers) | Comprehensive curated list of MCP servers |
| [MuhammadUsmanGM/claude-code-best-practices](https://github.com/MuhammadUsmanGM/claude-code-best-practices) | Best-practices wiki: setup, CLAUDE.md templates, workflows, multi-agent patterns, cost optimization |

### Slash command collections
| Repo | Description |
|------|-------------|
| [qdhenry/Claude-Command-Suite](https://github.com/qdhenry/Claude-Command-Suite) | 119+ professional slash commands: code review, security, architecture, features |
| [iannuttall/claude-sessions](https://github.com/iannuttall/claude-sessions) | Session tracking and documentation commands |

### Configuration and cookbooks
| Repo | Description |
|------|-------------|
| [wasabeef/claude-code-cookbook](https://github.com/wasabeef/claude-code-cookbook) | Settings and configurations to make Claude Code more useful |
| [shanraisshan/claude-code-best-practice](https://github.com/shanraisshan/claude-code-best-practice) | CLAUDE.md structure, skill authoring, hook patterns, sub-agent orchestration |
| [FlorianBruniaux/claude-code-ultimate-guide](https://github.com/FlorianBruniaux/claude-code-ultimate-guide) | Beginner to power user guide with production-ready templates |

### MCP directories
- [Glama MCP Servers Directory](https://glama.ai/mcp/servers) — searchable web directory of all MCP servers

---

## 10. Usage Monitor Tools

If you're hitting limits or want visibility into what's being spent:

| Tool | Description |
|------|-------------|
| [CC Usage (ryoppippi/ccusage)](https://github.com/ryoppippi/ccusage) | CLI tool analyzing Claude Code logs with cost and token dashboard |
| [ccflare (snipeship/ccflare)](https://github.com/snipeship/ccflare) | Web UI dashboard for comprehensive usage tracking |
| [Claude Code Usage Monitor](https://github.com/Maciek-roboblog/Claude-Code-Usage-Monitor) | Real-time terminal-based token monitoring |

---

## Quick Reference: Highest-Impact Tips to Do Right Now

1. **Add the `cc` alias** — `alias cc='claude --dangerously-skip-permissions'`
2. **Run `/init` and cut the output in half** — generate a starter CLAUDE.md, delete everything Claude already does correctly
3. **Add a PostToolUse auto-format hook** — never approve a Prettier run again
4. **Add a PreToolUse hook blocking `rm -rf`/`drop table`** — destructive command guardrail
5. **Set `CLAUDE_CODE_SUBAGENT_MODEL=claude-sonnet-4-6`** — save money on subagent tasks
6. **Install your language's LSP plugin** — highest-ROI plugin, gives Claude automatic diagnostics
7. **Add `ultrathink` to hard prompts** — forces extended reasoning on architecture/debugging
8. **Give Claude a test command in every implementation prompt** — 2–3x quality improvement per Boris Cherny
9. **Use `claude --worktree` for parallel feature work** — isolated branches, no conflicts
10. **Start fresh sessions instead of grinding through degraded ones** — `/clear` + focused prompt beats marathon sessions

---

## Sources

- [Claude Code Reddit Community Roundup (morphllm.com)](https://www.morphllm.com/claude-code-reddit)
- [50 Claude Code Tips and Best Practices (builder.io)](https://www.builder.io/blog/claude-code-tips-best-practices)
- [Best MCP Servers for Claude Code 2026 (claudefa.st)](https://claudefa.st/blog/tools/mcp-extensions/best-addons)
- [CLAUDE.md Best Practices via Prompt Learning (arize.com)](https://arize.com/blog/claude-md-best-practices-learned-from-optimizing-claude-code-with-prompt-learning/)
- [Claude Code Hooks Guide (eesel.ai)](https://www.eesel.ai/blog/hooks-in-claude-code)
- [awesome-claude-code (hesreallyhim)](https://github.com/hesreallyhim/awesome-claude-code)
- [awesome-claude-code-toolkit (rohitg00)](https://github.com/rohitg00/awesome-claude-code-toolkit)
- [Claude Code Best Practices (Anthropic official)](https://www.anthropic.com/engineering/claude-code-best-practices)
- [Claude Code Hooks Tutorial (blakecrosley.com)](https://blakecrosley.com/blog/claude-code-hooks-tutorial)
- [The 15 MCP Servers Worth Installing (codersera.com)](https://codersera.com/blog/best-mcp-servers-claude-code-cursor-2026/)
