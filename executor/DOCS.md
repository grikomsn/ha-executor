# Executor

This app runs [Executor](https://executor.sh)'s self-host server on Home
Assistant. Executor holds the apps your agents use (MCP servers, OpenAPI and
GraphQL tools, skills, schedules, webhooks and workflows) and the accounts
they need, and serves all of them to Claude Code, Codex, Cursor or any other
MCP client through one endpoint, `https://<domain>/mcp`. Everything runs in
this one app: the dashboard, the MCP endpoint, sign-in, the app runtime and
an embedded database.

It can also publish Executor over HTTPS without opening router ports, using
either of:

- **Cloudflare Tunnel** on a domain or subdomain of your choice
  (`executor.example.com`).
- **Tailscale** as its own tailnet node (`executor.tail1234.ts.net`), with
  Serve for tailnet devices only, or Funnel for the public internet.

> Executor 2 is in beta upstream, and so is this app. Keep backups, and
> expect changes between versions. This app is not made or supported by the
> Executor team. Report problems with the app here.

## Before you start

**Pick one address.** Executor accepts sign-ins only at the exact address in
`domain`, so decide first how you'll reach it:

| You want | Use | `domain` |
| --- | --- | --- |
| Agents and browsers anywhere, webhooks from other services | Cloudflare Tunnel | `executor.example.com` |
| Only your own devices | Tailscale Serve | `executor.<tailnet>.ts.net` |
| Your own devices, plus public webhooks | Tailscale Funnel | `executor.<tailnet>.ts.net` |

**The first person to open a new Executor becomes its owner.** This app
keeps that person you: until setup is done, every page asks for a one-time
setup code that is printed only in the app's **Log** tab (see
[First run](#first-run)).

## Install

1. In Home Assistant go to **Settings → Apps → Install app**, open the
   three-dot menu, choose **Repositories** and add
   `https://github.com/grikomsn/ha-executor`.
2. Install **Executor**. Home Assistant downloads the prebuilt image
   (`ghcr.io/grikomsn/ha-executor`, signed with Cosign).
3. Fill in the options below, then start the app and watch the **Log** tab.

## Options

| Option | Required | Description |
| --- | --- | --- |
| `domain` | yes | The address you open Executor at, for example `executor.example.com`. `https://` is added for you. Sign-in, OAuth redirects and links all use it. |
| `usage_analytics` | | On by default, as upstream. Executor sends anonymous usage events (which features run and fail, never tool inputs, names, URLs or credentials) to the Executor team. Turn it off to send nothing. |
| `allow_private_network` | | Lets Executor apps reach private addresses on your network, such as Home Assistant itself at `http://homeassistant:8123`. Off by default: apps reach the public internet only. |
| `sso_*` | | OIDC single sign-on. See [Single sign-on](#single-sign-on). |
| `cloudflare_tunnel_token` | | Turns on the built-in Cloudflare Tunnel. |
| `tailscale`, `tailscale_auth_key`, `tailscale_hostname`, `tailscale_funnel` | | Turn on the built-in Tailscale node. |
| `tailscale_tailnet_access` | | Lets Executor apps reach other machines on your tailnet. See [Apps that talk to your tailnet](#apps-that-talk-to-your-tailnet). |
| `debug` | | Also shows the Tailscale daemon's log. |
| `env_vars` | | Any other [Executor setting](https://executor.sh/docs/run/self-host/deploy#private-network-fetch-worker-and-mcp-client-limits), applied last. `HOST`, `PORT`, `BETTER_AUTH_URL` and the data folder are set by the app. |

Executor's own update notice is turned off: updates come through Home
Assistant.

Apps in Executor's new format (built with `apps` 2 or later) are on by
default, as in the upstream image. To turn them off, set
`EXECUTOR_APPS_PLATFORM` to `false` in `env_vars`: such apps then stay listed
but stop running, and come back with their data when you turn it on again.

### Single sign-on

Executor always has email-and-password accounts. To also let people sign in
through an OpenID Connect provider (Authentik, Keycloak, Google Workspace,
Microsoft Entra ID, …):

1. Register an OIDC client with your provider, with redirect URI
   `https://<domain>/api/auth/callback/sso`.
2. Set all four options: `sso_discovery_url` (the provider's
   `https://…/.well-known/openid-configuration`), `sso_client_id`,
   `sso_client_secret` and `sso_allowed_domains` (for example
   `example.com,example.org`).
3. Restart the app. After setup, the sign-in page shows **Continue with SSO**.

New SSO users with a verified email at an allowed domain join without an
invitation. Password sign-in keeps working if the provider is unreachable.

## Option A: Cloudflare Tunnel on your own domain

Needs a domain whose DNS is on Cloudflare.

1. In the Cloudflare dashboard open **Zero Trust → Networks → Connectors
   (Tunnels) → Create a tunnel**, choose **Cloudflared**, and name it.
2. Copy the token from the install command (the long string after
   `--token`). Skip the install step; this app runs cloudflared itself.
3. Add a **published application** (public hostname) route:
   - Subdomain and domain: whatever you want, e.g. `executor` +
     `example.com`.
   - Service: `HTTP` and `localhost:4400`.
   Cloudflare creates the DNS record for you.
4. In the app, set `cloudflare_tunnel_token` to the token and `domain` to the
   hostname from step 3, then (re)start the app. The log should show
   `Registered tunnel connection`.

Each tunnel token should be used by one running app only. If two apps run
with the same token, Cloudflare splits requests between them.

Cloudflare settings that break MCP clients on this hostname:

- **Cloudflare Access** in front of the whole hostname: MCP clients and
  webhook senders can't complete the Access login.
- **Bot Fight Mode** or WAF challenges: agents can't solve challenges. Skip
  the Executor hostname in those rules.

## Option B: Tailscale Serve or Funnel

The app joins your tailnet as a separate machine (default name `executor`), so
Executor gets its own `https://executor.<tailnet>.ts.net` address on port
443. This is independent of the Tailscale app you may already run for Home
Assistant.

1. In the Tailscale admin console under **DNS**, enable **MagicDNS** and
   **HTTPS Certificates**.
2. For Funnel (public internet), allow it in the tailnet policy file, for
   example:

   ```json
   "nodeAttrs": [{ "target": ["autogroup:member"], "attr": ["funnel"] }]
   ```

3. In the app, turn on `tailscale` and optionally set `tailscale_hostname`
   and `tailscale_funnel`. Either paste an auth key into `tailscale_auth_key`,
   or leave it empty and open the login URL that appears in the **Log** tab.
4. Set `domain` to the full name, e.g. `executor.tail1234.ts.net`. The log
   prints it once the node is up; restart the app after changing `domain`.
5. In the Tailscale admin console, disable key expiry for the new machine so
   it doesn't drop off the tailnet.

If a machine with the same name already exists in your tailnet, the new one
gets a suffix like `executor-1`. Remove the old machine first to keep the
name.

With Serve, everything works from tailnet devices, including connecting
accounts over OAuth (your browser handles the redirect). Services outside the
tailnet can't reach it, so public webhooks need Funnel. The first Funnel
request can take a few minutes while Tailscale provisions the certificate and
public DNS.

## First run

1. Open `https://<domain>`. Instead of Executor you see **Set up Executor**,
   asking for a setup code.
2. Copy the code from the app's **Log** tab:

   ```text
   [setup-gate] Executor has no owner yet, and whoever sets it up becomes its owner.
   [setup-gate] Until that is done, https://executor.example.com asks for this one-time setup code:
   [setup-gate]   setup code: 7J7P-BGTP-CDZX
   ```

   A new code is made at every start. Ten wrong codes in ten minutes lock
   the form for a while.
3. Create your administrator account and organization. Once that's done, the
   gate opens for good and stays out of the way, also after restarts.
4. Connect an agent to `https://<domain>/mcp`, for example:

   ```sh
   claude mcp add --transport http --scope user executor 'https://executor.example.com/mcp'
   codex mcp add executor --url 'https://executor.example.com/mcp'
   ```

   Then sign in from the client (`/mcp` in Claude Code, `codex mcp login
   executor`). See [Add an MCP client](https://executor.sh/docs/mcp-clients).
5. To add people, invite them under **Members**, or turn on
   [single sign-on](#single-sign-on).

## Apps that talk to Home Assistant

An Executor app can call Home Assistant's REST or WebSocket API, so your
agents can read sensors or run scripts with the rules and approvals you give
the app. Turn on `allow_private_network`, use `http://homeassistant:8123` as
the address, and store a
[long-lived access token](https://www.home-assistant.io/docs/authentication/#your-account-profile)
as an account in Executor.

## Apps that talk to your tailnet

By default the Tailscale node only brings Serve and Funnel traffic in:
Executor apps can't reach other tailnet machines, such as an MCP server at
`https://db.<tailnet>.ts.net`. To let them:

1. Turn on `tailscale` (see [Option B](#option-b-tailscale-serve-or-funnel)),
   `tailscale_tailnet_access` and `allow_private_network`. Executor counts
   tailnet addresses (`100.x`) as private.
2. Make sure **MagicDNS** is enabled for the tailnet, then restart the app.
   The log shows `Tailnet access for apps: on`.
3. Use the machine's full name in the app, e.g. `https://db.<tailnet>.ts.net`.

The node then runs with a real network interface (`tailscale0`) inside this
app's container instead of in userspace, and MagicDNS answers this app's DNS
lookups. Names outside the tailnet, including `homeassistant`, are still
resolved by Home Assistant's DNS, unless the tailnet overrides local DNS in
its DNS settings. Subnet routes and exit nodes are not used, and nothing
changes on the host.

Tailnet devices can then also reach this app's port 4400 at the node's
`100.x` address. That is the same Executor that Serve publishes, over plain
HTTP inside the encrypted tailnet. Use your tailnet's access controls to
limit who can reach the node.

## Using another proxy

To reach Executor through something else, such as the community
**Cloudflared** app or nginx, enable this app's `4400/tcp` port in
**Network** and point the proxy at `http://homeassistant:<host port>`. Set
`domain` to the address people open through that proxy.

That port also serves Executor over plain HTTP on your LAN, and Executor then
sees the proxy's address for every client. For per-client rate limits, add
the proxy's address with `EXECUTOR_TRUSTED_PROXIES` in `env_vars`.

## App web pages

An Executor app with a UI gets its own address,
`<app>.<organization>.<base>`, which needs `EXECUTOR_APP_UI_BASE_URL` in
`env_vars` and wildcard DNS and TLS for `*.<organization>.<base>`. Tailscale
certificates can't cover that, and on Cloudflare it needs a certificate for
two subdomain levels (Advanced Certificate Manager). See
[Serving app web pages](https://executor.sh/docs/run/self-host/deploy#serving-app-web-pages).

## Backups and updates

- Home Assistant backups include this app's data folder: the database, app
  source and builds, the generated `auth-secret.key` and `encryption.key`,
  and Tailscale state. The app is stopped while it is backed up
  (`backup: cold`) so the database is copied consistently.
- The encryption key unlocks every account credential saved in Executor.
  Treat backups that include this app as sensitive, set a backup password,
  and restore the whole folder together: a database without its key can't
  read its credentials.
- Executor's own traces are kept for the running container only and start
  empty after an update.
- The app version follows the Executor release it is built on (`2.0.0-beta.129`).
  While Executor is in beta, the app multiplies the beta number by 100 and
  counts its own packaging updates in the last two digits: `2.0.0-beta.9501`
  is Executor 2.0.0-beta.95 with one packaging update.
  Updates download a new prebuilt image and can migrate the database, so let
  Home Assistant back the app up before updating. Release notes:
  <https://github.com/grikomsn/ha-executor/releases>.

## Moving from another Executor

A new Executor starts empty; nothing is copied from Executor Cloud, the
desktop app or the CLI. Add your apps again (from the catalog, or deploy
custom ones after `executor login --host https://<domain>`), reconnect
accounts, and point each MCP client at the new `/mcp` address. See
[Move from a local Executor](https://executor.sh/docs/run/self-host/storage-and-updates#move-from-a-local-executor).

## Troubleshooting

- **App stops right after start:** the log says which option is missing or
  wrong. Some Executor settings in `env_vars`, such as
  `EXECUTOR_APP_UI_BASE_URL` or `EXECUTOR_TRUSTED_PROXIES`, also stop it
  from starting when they are invalid; the log names the setting.
- **First start is slow:** creating the database can take a minute or more
  on slow storage. The log says `Executor is still starting` every 15
  seconds, then `Executor is ready at https://<domain>`.
- **Sign-in fails or redirects to the wrong address:** you opened Executor at
  an address other than `domain`. Executor checks the exact scheme, host and
  port.
- **The setup page is gone but nobody set Executor up:** it isn't. The gate
  opens only after Executor reports an owner; check the **Members** page.
- **`tailscale serve failed`:** enable HTTPS certificates for the tailnet.
  **`tailscale funnel failed`:** add the `funnel` node attribute.
- **An app can't reach a tailnet machine:** turn on both
  `tailscale_tailnet_access` and `allow_private_network`, and use the full
  `<machine>.<tailnet>.ts.net` name. If the log says `MagicDNS did not take
  over`, enable MagicDNS for the tailnet and restart the app.
- **Executor stops answering for a while after an update:** a few minutes
  after the first start on a version that cleans up its database, a very
  large database can pause Executor several times, usually for seconds and
  longer on a slow disk. Let it finish instead of restarting the app.
- **`Executor stopped responding`:** an app's code is blocking the server.
  With the watchdog on, Home Assistant restarts the app once the health check
  fails three times. To restart sooner, set `EXECUTOR_HOST_STALL_RESTART` to
  `true` in `env_vars`.
