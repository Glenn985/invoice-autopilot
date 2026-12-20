# Zoho Catalyst: CLI, MCP and agent integration

My notes from deploying Invoice Autopilot to Zoho Catalyst with Claude Code. Step-by-step setup: [Deploy to Zoho Catalyst](deploy-catalyst.md).

## Setup

- **What I did:** installed the Catalyst CLI with npm, signed in to the **US data centre**, and installed the **Catalyst plugin for Claude Code**. The plugin bundles skills and the MCP server config.
- **One snag:** installing the CLI globally failed on permissions, because npm wanted to write to a system folder. Installing it into my home folder (`npm install -g --prefix ~/.npm-global zcatalyst-cli`) avoided needing an admin password.

## Key terms

- **Catalyst CLI:** a tool for using Catalyst from my computer's terminal. It links a folder to a project (`catalyst init`), registers an app (`catalyst appsail:add`) and deploys (`catalyst deploy`).
- **Callback (redirect URI):** the address a service sends you back to when an operation is finished. In OAuth it's where Xero or Google send the user after sign-in, with a one-time code. The provider only redirects to addresses registered in advance. Any mismatch fails with `redirect_uri_mismatch`. I hit this with both Google and Xero after moving the app from `localhost` to Catalyst.
- **Plugin:** a package that extends an existing application. The Catalyst plugin for Claude Code bundles four things:
  - **skills:** instructions for building on Catalyst (AppSail, Stratus, SDKs, …)
  - **the MCP server config**
  - **a `/switch-dc` command** to change data centre
  - **a small script that runs when Claude Code starts:** it reads the project's `.catalystrc` and checks the CLI and Node.js versions

## MCP and OAuth

- **How it connects:** Claude Code (the **MCP client**) connects to Catalyst's **MCP server** through **OAuth**. During sign-in a temporary `localhost` port receives the authorization callback.
- **Two separate sign-ins:** the CLI (`catalyst login`) and MCP (`/mcp` in Claude Code). Being signed in to one doesn't sign you in to the other.

## Dynamic tool discovery

Catalyst has hundreds of MCP tools. Listing all of them would fill the model's context window, so the server exposes only five "meta" tools, and the model works through them in order:

1. `listProducts`: which services are there (here, just `CatalystbyZoho`)
2. `getFeatures`: the feature groups in a service
3. `listTools`: the tools in a group
4. `getSchema`: the exact inputs a tool needs, so the model doesn't guess
5. `executeTool`: run it

The model only loads what it needs for the current task.

## Architecture: who does what

| Piece | Job |
|---|---|
| **Skills** | Development instructions: how to build correctly for Catalyst |
| **MCP** | Managing cloud resources: list projects and buckets, read logs |
| **CLI** | Development and deployment commands |
| **Catalyst (AppSail + Stratus)** | Hosts the app and its files, independent of Claude Code and my laptop |
| **The app itself** | Uses the Catalyst Python SDK to save files in Stratus |

Two things I only learned by doing it:

- **MCP has gaps.** It could list my projects and buckets, but its environment-variable tool didn't work for AppSail apps. Settings had to go through the CLI and `app-config.json` instead.
- **The app doesn't store a Catalyst key.** Catalyst adds credentials to the headers of every request it forwards to the app, and the SDK reads them from there. Background work has to carry those headers with it, or it can't reach storage.

## What changed in the app to run on Catalyst

| Catalyst behaviour | What I changed |
|---|---|
| The app is stopped after about 5 minutes idle, and its disk goes with it | Data moved from local files to a **Stratus bucket** |
| Up to 5 copies can run at once | OAuth state is **signed** instead of kept in memory. Two copies refreshing the Xero token at once is handled |
| Requests time out after **30 seconds** | Invoices are read by the AI **in the background**, and the page refreshes itself |
| Nothing runs while the app is asleep | Gmail is checked when the inbox is opened, or by a scheduler |
| It's on the public internet | **Password login** on every page; the app stays locked if no password is set |
| The start command runs without a shell | `serve.py` reads the port from `X_ZOHO_CATALYST_LISTEN_PORT` |

## Gotchas

- **Settings get replaced on deploy.** For a linked AppSail app, every deploy replaces *all* environment variables with the ones in `app-config.json`, and anything set in the console is lost. I keep hosted settings in a git-ignored `.env.catalyst`, and the build script writes them into the config.
- **Behind Catalyst's proxy, the app sees an internal host name**, not its public address. My check against forms from other websites compared the two and blocked the app's own upload form. The fix was to also accept the public address (`PUBLIC_BASE_URL`).
- **Catalyst sends `X-Frame-Options: DENY`**, which can stop the PDF preview showing inside the review page. I added an "open in a new tab" link.
- **Packages must be built for Linux.** My Mac's packages won't run on Catalyst's servers, so the build downloads Linux x86-64 versions for Python 3.13. I tested the build in a matching Docker container before deploying.
