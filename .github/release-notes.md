Persistent memory for Claude Code: memory tools, relevant context on every prompt, and automatic capture.

Automatic capture sends each prompt and final answer to your Continuum server. Turn it off, or exclude folders and repositories, under continuum in `/plugin`.

## Install

Needs Claude Code and Node.js 18 or newer.

1. Sign in at [continuum.sshogunn.org](https://continuum.sshogunn.org), open **Connections** and create a token. It is shown once and expires after one year.
2. In Claude Code:
   ```
   /plugin marketplace add SSShogunn/continuum
   /plugin install continuum@continuum
   ```
3. Paste the token when asked, then restart Claude Code.

## Update

Auto-update is off by default. Turn it on under `/plugin` → **Marketplaces** → `continuum`, or update by hand and restart Claude Code:

```bash
claude plugin marketplace update continuum
claude plugin update continuum@continuum
```

The plugin shows these commands at session start when a newer version is released, checking GitHub at most once a day. Create `~/.continuum/update-check-disabled` to stop the check, for example on a pinned install.

## Install exactly this version

If the marketplace is already added, remove it first and have your token ready:

```bash
claude plugin marketplace remove continuum
```

Then, in Claude Code:

```
/plugin marketplace add SSShogunn/continuum#v{{VERSION}}
/plugin install continuum@continuum
```

A pinned install does not receive later versions.
