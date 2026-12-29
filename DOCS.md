# Claude Code Agent

Claude Code on your Home Assistant, reachable in two ways:

- **Remote Control**: a full Claude Code session you use from [claude.ai/code](https://claude.ai/code) or the Claude mobile app. Needs steps 1 to 3.
- **Assist**: Claude in the Home Assistant chat panel and on voice satellites. Needs steps 1 and 4.

You need a paid Claude subscription that includes Claude Code, such as Pro or Max.

## Step 1: Log in to Claude

1. Start the add-on and open its **Web UI**. You get a terminal.
2. Run `claude auth login` and follow the instructions it prints.
3. Wait up to a minute. The **Log** tab should show `Starting Claude Code daemon...`.

You do this once. Until then the log repeats "Claude is not authenticated yet", which is expected.

## Step 2: Open Remote Control

Open [claude.ai/code](https://claude.ai/code) or the Claude mobile app with the same account. A session named **Home Assistant** appears in the list.

It can already edit your configuration files. Step 3 lets it see and control Home Assistant itself.

## Step 3: Set up HA-MCP

[HA-MCP](https://github.com/homeassistant-ai/ha-mcp) is a separate, free integration that gives Claude its Home Assistant tools. It needs Home Assistant 2026.12.1 or newer.

1. Go to **Settings → Marketplace**, search for **HA-MCP** and install it. Then restart Home Assistant.
2. Go to **Settings → Devices & Services → Add Integration**, search for **HA-MCP** and choose **HA-MCP Server** (not "File & YAML Tools").
3. Fill in the form:
   - **Administrator access token**: click your name at the bottom of the sidebar, open **Security**, and under **Long-lived access tokens** select **Create token**. Paste it here.
   - **Remote access**: leave it disabled.
   - **Network access**: choose **Local network**. With the default, "this machine only", this add-on cannot connect.
4. Save the form, then open **HA-MCP Server → Configure** and copy the URL marked **(direct access)**. It looks like `http://192.168.1.10:9584/private_xxxx`. Do not use the one containing `/api/webhook/`. If the address is `127.0.0.1`, `localhost` or `homeassistant.local`, replace it with your Home Assistant's IP address.
5. Back in this add-on, open **Configuration**, paste it into **HA-MCP server URL**, select **Save**, and restart the add-on.

**Check it:** the log should say `ha-mcp is reachable`. Then ask Claude "what lights do I have?".

The URL works like a password with administrator rights. Don't share it.

## Step 4: Set up Assist

This does not need HA-MCP.

1. **Settings → Devices & Services → Add Integration → Model Context Protocol Server**. Keep the default **Assist** API. This is part of Home Assistant and is not the same as HA-MCP.
2. **Settings → Voice assistants → Expose**: choose the devices Claude may control.
3. Restart Home Assistant itself (**Settings → System → Restart**), not just this add-on.
4. **Settings → Devices & Services**: add **Claude Code Agent** from the **Discovered** section, then select **Add a Claude agent** on its card.
5. **Settings → Voice assistants**: add an assistant and choose your new agent under **Conversation agent**.

## If the Home Assistant tools are missing

Look in the **Log** tab:

| The log says | What to do |
|---|---|
| `HA-MCP server URL is not set` | Do step 3 |
| `not a complete URL` | Copy the whole URL again, starting with `http://` |
| `ha-mcp is not answering` or `did not answer` | Check that HA-MCP is running and **Network access** is **Local network** |
| `points to 127.0.0.1` or `localhost` | Copy the URL again, or replace the address with your Home Assistant's IP |
| `HTTP 404` | The URL changed. Copy it again from HA-MCP |
| `ha-mcp is reachable`, but Claude has no tools | Restart this add-on. This can happen after Home Assistant restarts |

The [README](https://github.com/MartinNuc/hass-claude-code#readme) has more detail, including all options, security notes and other problems.
