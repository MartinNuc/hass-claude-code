# Claude Code Agent — Home Assistant Add-on

Runs [Claude Code](https://claude.ai/code) on your Home Assistant host and gives you two ways to talk to it.

**Remote Control** — a persistent Claude Code session you drive from [claude.ai/code](https://claude.ai/code) or the Claude mobile app. It has a shell, read-write access to your HA config, and Home Assistant tools over MCP. Ask it to write an automation, debug a template, restructure a dashboard, or explain what changed last week. This is the "configure my house by talking to it" surface, and it works from your phone.

**Assist** — Claude as a Home Assistant conversation agent, so you can use it from the HA chat panel or a voice satellite. Deliberately far more limited: no shell, no files, no web. It can only reach the entities you explicitly expose to Assist.

```
claude.ai/code or mobile app ──▶ Remote Control session ──▶ shell + files + HA tools
HA chat panel or voice ────────▶ Assist agent ───────────▶ your exposed entities only
```

Both run in one container on your HA host, sharing one Claude login and nothing else.

---

## What you need

| Requirement | Notes |
|---|---|
| Home Assistant OS or Supervised | A Container/Core install cannot run add-ons |
| Claude Max or Pro subscription | You log in once, interactively. There is no API-key option. |
| [HA-MCP](https://github.com/homeassistant-ai/ha-mcp) | Optional, but it's what gives the Remote Control session its Home Assistant tools. Free, installed separately in [step 4](#step-4--give-claude-your-home-assistant-tools-optional), needs Home Assistant 2026.12.1 or newer |

**Upgrading from 1.x?** Version 2.0 replaces the HA Vibecode Agent. See [Upgrading from 1.x](#upgrading-from-1x).

---

## Setup

### Step 1 — Add this repository

[![Open your Home Assistant instance and show the add add-on repository dialog with a specific repository URL pre-filled.](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2FMartinNuc%2Fhass-claude-code)

Click the button above, then **Add**. Or do it by hand: **Settings → Apps → Install app → ⋮ → Repositories**, paste `https://github.com/MartinNuc/hass-claude-code`. (Recent Home Assistant versions call add-ons *apps*; older ones show **Settings → Add-ons → Add-on Store**.)

Find **Claude Code Agent** in the store, click **Install**, then **Start**.

### Step 2 — Log in to Claude

Claude Code needs one interactive login. The add-on ships a web terminal for exactly this.

1. Open the add-on's **Web UI** tab. You get a shell inside the container.
2. Run `claude auth login` and follow the browser flow it prints.
3. Within a minute the log shows `Starting Claude Code daemon...`.

Your credentials are stored on the add-on's own volume and survive restarts and reboots. Until you do this, the log repeats "Claude is not authenticated yet" every 60 seconds — that's expected, not an error.

### Step 3 — Connect Remote Control

Open [claude.ai/code](https://claude.ai/code) or the Claude mobile app, signed in as the account you just used. A session named **Home Assistant** appears in the Remote Control list with a green dot.

That's Remote Control working. It can already use a shell and edit your config. To give it Home Assistant tools as well, continue to step 4.

### Step 4 — Give Claude your Home Assistant tools (optional)

This lets the Remote Control session read entity states, build automations and dashboards, and control devices, rather than only editing YAML by hand. The tools come from [HA-MCP](https://github.com/homeassistant-ai/ha-mcp), a separate project. You install it once, copy one URL, and paste it here.

You need Home Assistant 2026.12.1 or newer (**Settings → About**).

**1. Install HA-MCP.** Go to **Settings → Marketplace**, accept its first-run warning if you see one, search for **HA-MCP**, and click **Install**. Then restart Home Assistant: **Settings → System → Restart**.

**2. Start its server.** Go to **Settings → Devices & Services → Add Integration**, search for **HA-MCP**, and choose **HA-MCP Server**. Don't choose *HA-MCP File & YAML Tools*; that one doesn't start a server.

**3. Fill in the form.**

| Field | What to enter |
|---|---|
| Administrator access token | Click your name at the bottom of the sidebar → **Security** → **Long-lived access tokens** → **Create token**, and paste it here |
| Remote access through Home Assistant | Leave disabled. This add-on doesn't need it |
| Network access | **Local network**. The default, *this machine only*, blocks this add-on |

> **Safer than your own token:** create an account just for HA-MCP under **Settings → People → Add person**, with **Allow login**, **Local access only** and **Administrator** on. Enter that account's user name and password in the form instead of a token. Never enter your own login there.

**4. Copy the URL.** Do this last, once the form is saved. Go to **Settings → Devices & Services → HA-MCP → HA-MCP Server → Configure** and copy the URL marked **(direct access)**. It only appears when **Network access** is **Local network**; if you change that setting, save, then open **Configure** again to see it. It looks like this:

```
http://192.168.1.10:9584/private_xxxxxxxxxxxx
```

Don't use the one containing `/api/webhook/`.

Check the address between `http://` and `:9584`. It should be your Home Assistant's IP address. If it says `127.0.0.1`, `localhost` or `homeassistant.local`, replace just that part with the IP address (**Settings → System → Network**); those names don't lead to Home Assistant from inside an add-on.

> Treat this URL like a password: anyone on your network who has it can control your Home Assistant as an administrator. Don't paste it into a chat, a screenshot or a public repo. If it leaks, turn on **Regenerate connect secrets now** on the same screen, then paste the new URL into this add-on.

**5. Paste it here.** Open Claude Code Agent → **Configuration**, paste it into **HA-MCP server URL**, click **Save**, then **Restart** the add-on.

**6. Check that it works.** The add-on's **Log** tab should say:

```
ha-mcp is reachable; Remote Control has Home Assistant tools.
```

Then ask Claude *"what lights do I have?"* from claude.ai/code. If the log says something else, it names the problem; see [Troubleshooting](#troubleshooting).

<details>
<summary><b>Already using the HA-MCP app (add-on) instead of the integration?</b></summary>

That works too. Run only one HA-MCP server, so don't add the integration's *HA-MCP Server* entry as well.

1. On the HA-MCP app's page, turn on **Start on boot**. It is off by default, and without it your tools disappear after a reboot.
2. Start the app and open its **Log** tab. Copy the URL after `MCP Server URL:`. It uses port 9583. If it contains `<home-assistant-ip>`, replace that with your Home Assistant's IP address.
3. Paste it into **HA-MCP server URL** as in step 5 above.
4. HA-MCP recommends also installing its integration and adding **HA-MCP File & YAML Tools**; without it the app can do much less.

</details>

### Upgrading from 1.x

Version 2.0 uses HA-MCP instead of the HA Vibecode Agent. Until you set it up, Remote Control still works but has no Home Assistant tools. Assist and your Claude login are not affected.

1. Do [step 4](#step-4--give-claude-your-home-assistant-tools-optional) above.
2. Once the log says `ha-mcp is reachable`, uninstall the HA Vibecode Agent if nothing else uses it.

The old **HA Vibecode Agent URL** and **API key** options are gone, and their saved values are ignored.

---

## Setting up Assist

This gives you Claude in the Home Assistant chat panel and on voice satellites.

### Step 1 — Add HA's MCP Server integration

**Settings → Devices & Services → Add Integration → Model Context Protocol Server.** Keep the default **Assist** API.

This is how Claude actually controls your devices during an Assist conversation. Without it Claude will chat happily and control nothing.

There is nothing to configure on the add-on side for this — it reaches Home Assistant through the Supervisor automatically.

### Step 2 — Expose the entities you want it to reach

**Settings → Voice assistants → Expose.** Add your lights, switches, covers, whatever you want reachable.

The Assist agent sees nothing outside this list. That, plus having no shell and no file access, is the whole security model — so this list is worth being deliberate about.

### Step 3 — Restart Home Assistant

The add-on copies its integration into your config directory at startup, and Home Assistant only loads custom integrations at Core startup. **Settings → System → Restart**.

### Step 4 — Add the integration

Home Assistant should show **Claude Code Agent** under **Settings → Devices & Services → Discovered**. Click **Add**, then **Submit**.

If it isn't there, check that you restarted Home Assistant itself (step 3), not just the add-on, and reload the page in your browser. Then try **Settings → Devices & Services → Add Integration → Claude Code Agent**. The connection details are pre-filled from the add-on — just click **Submit**.

You never need to re-enter these details: if the add-on's address or token changes (say you reinstall it from a different source), it tells Home Assistant and the integration follows it.

### Step 5 — Create an agent

On the integration's card, click **Add a Claude agent**:

- **Name** — what you'll see in the pipeline picker
- **Model** — `sonnet` is the default. Use `haiku` for voice, where speed matters more than depth. `opus` for complex requests you're willing to wait a few seconds for. Model and effort are independent knobs — a fast model at high effort and a strong model at low effort are both reasonable places to land.
- **Effort** — how hard Claude thinks before answering. Leave it empty to use
  Claude Code's default. `low` suits voice, where a fast answer beats a
  thorough one; `high` and above are worth it for requests that need real
  reasoning, at the cost of seconds and tokens on every turn.
- **Instructions** — an optional system prompt
- **Allow web search** — off by default; see below

You can add several agents with different models and point different pipelines at each.

### Optional: giving the Assist agent more reach

By default the Assist agent can do exactly one thing: call Home Assistant's intent tools on the entities you exposed. Two capabilities can be added on top, and both are worth a moment's thought first.

**Web search** is a checkbox on each agent. Turn it on and that agent can search and fetch the web. It makes every turn slower and more expensive, so it suits the chat panel better than a kitchen speaker — which is why it's per agent rather than global.

**Extra MCP servers** are defined once from the add-on's Web UI terminal, then granted to individual agents.

```bash
cd /config
claude mcp add --transport http weather https://mcp.example.com/mcp \
  --header "Authorization: Bearer sk-..."
claude mcp list          # connects to each one and reports whether it works
```

Then **restart the add-on**, and pick which agents may use it: Settings → Devices & Services → Claude Code Agent → your agent → Configure → **Extra MCP servers**. An agent with nothing selected reaches only your Home Assistant entities, exactly as before.

Servers defined this way are also available to the Remote Control session, which gets all of them.

> **Selecting a server grants that agent every tool the server exposes.** There is no per-tool control. Before you tick one, note what an Assist turn actually is: it runs **unattended**, and it's invocable by anyone who can talk to a voice satellite — guests, children, a TV playing audio. There's no permission prompt, because there's no screen to show one on. So an MCP server that sends email, spends money or unlocks a door becomes reachable by speech. That is fine if you meant it and a nasty surprise if you didn't.

> Each server also adds connection time and its tool descriptions to **every** turn for the agents that select it. A slow server can push turns past the add-on's 60-second limit.

`/config/.mcp.json` holds whatever credentials your servers need. It lives in `/addon_configs/<slug>/` and is included in Home Assistant backups. The add-on tightens it to mode 600 at every start; `claude mcp add` creates it more permissively, so it can sit world-readable between adding a server and your next add-on restart.

If you previously used `claude mcp add --scope user`, those servers no longer reach Assist agents — re-add them with `cd /config` and `--scope project` as above, then remove the old registration with `claude mcp remove --scope user <name>` so the server is not defined twice. A `--scope user` server that is never removed keeps reaching your Remote Control session, which is harmless, but it means the same server now lives in two places.

### Step 6 — Point a pipeline at it

**Settings → Voice assistants → Add assistant** (or edit an existing one) → set **Conversation agent** to the agent you just created.

Talk to it from the Assist icon in the top-right of the sidebar. Try *"which lights are on?"*, then *"turn them off"*.

---

## Options reference

| Option | Default | What it does |
|---|---|---|
| Claude Code Remote Control session name | `Home Assistant` | The name this instance shows at claude.ai/code. Change it if you run Claude Code on more than one machine. |
| HA-MCP server URL | — | The **(direct access)** URL from HA-MCP, see [step 4](#step-4--give-claude-your-home-assistant-tools-optional). Blank means the Remote Control session starts with no Home Assistant tools. |
| Log Claude daemon output (debugging) | off | Noisy debug logging. Turn on only if the Remote Control session never appears. |

---

## Security

**The two surfaces are deliberately unequal.** Remote Control has a shell and read-write access to your HA config; the real boundary is container isolation plus git, not permission prompts. The Assist agent runs each turn as a separate process with every built-in tool disabled — by default its entire capability is the entities you exposed. Web search can be enabled per agent, and MCP servers you register yourself are available to it. Shell, file and code-running tools never are, because an Assist turn runs unattended for anyone within earshot of a voice satellite.

**Keep your HA config in git.** Every change Claude makes is then committable and revertible. Before any significant work, ask it to commit a checkpoint.

**No secrets are baked into the image or this repository.** Your Claude credentials, HA tokens and the HA-MCP URL exist only at runtime, in the add-on's private volume or its options.

**Nothing is exposed to the internet.** The only ingress is Home Assistant's own, for the web terminal.

---

## Cost

Both surfaces bill against your Claude subscription. The Remote Control session consumes quota whenever it's active. Assist turns bill on top of that, capped at $0.50 per turn — a question is cheap, a request that controls devices costs more because Claude makes several tool calls to fulfil it.

Watch your usage at [claude.ai](https://claude.ai). Stop the add-on when you're not using it if consumption is a concern.

---

## Troubleshooting

**The log repeats "Claude is not authenticated yet"** — Step 2 isn't done. Open the Web UI and run `claude auth login`.

**No Remote Control session at claude.ai/code** — Confirm the add-on is running and you're signed into the same Claude account. If it's still missing, turn on **Log Claude daemon output** and restart; the log will then show what the session is waiting on.

**Remote Control has no Home Assistant tools** — Look in the add-on log after a restart:

| The log says | What to do |
|---|---|
| `HA-MCP server URL is not set` | Do [step 4](#step-4--give-claude-your-home-assistant-tools-optional) |
| `not a complete URL` | Copy the whole URL again, starting with `http://` |
| `ha-mcp is not answering` or `did not answer` | Check that HA-MCP is running, that its **Network access** is **Local network**, and that you copied the **(direct access)** URL |
| `points to 127.0.0.1` or `localhost` | That address is the add-on itself. Copy the URL again, or replace the address with your Home Assistant's IP |
| `HTTP 404` | The secret part of the URL is wrong or was regenerated. Copy it again |
| `ha-mcp is reachable`, but Claude has no tools | Restart this add-on. This can happen after Home Assistant itself restarts, because the HA-MCP integration restarts with it |

After a reboot, Remote Control waits up to two minutes for HA-MCP before it starts, so the session can take a little longer to appear.

**Assist replies but controls nothing** — Look for `HA MCP server reachable (HTTP 200)` in the add-on log. Anything else is printed as a loud multi-line error naming the cause. Then confirm the Model Context Protocol Server integration is installed and your entities are exposed.

**"Sorry, the Claude add-on isn't responding"** — The integration can't reach the add-on. Check the add-on is running, then look in the HA log for a `Prompt API call failed:` line, which names the underlying cause.

**Something broke without you changing anything** — Claude Code updates itself in the background and keeps the update across restarts. The add-on log names the version at start (`Claude Code 2.1.x (self-updated; ...)`); a new CLI release is worth suspecting, and worth reporting as an issue here.

More detail, including the exact `curl` commands to test each hop, is in [`docs/ASSIST_DEBUGGING.md`](docs/ASSIST_DEBUGGING.md).
