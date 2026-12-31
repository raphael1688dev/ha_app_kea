# Changelog

## Unreleased
- Web UI dependencies updated: fastapi 0.168.5 -> 0.170.8, anyio 4.16.0 -> 4.17.0 and annotated-types 0.8.0 -> 0.9.0. anyio 4.17.0 fixes a security problem (GHSA-g36m-r6gw-cj73) in functions the app does not use. The agent API now also answers `HEAD` requests on its read-only addresses, with the same token check as `GET`.

## 2.6.20
- Home Assistant's **Watchdog** (a switch on the app's page, off by default) now also notices when Kea itself has stopped: it checks every two minutes and restarts the app after two failed checks in a row. Until now it only noticed when the whole app had stopped. Turning it on is recommended.
- Error messages about a MAC address/DUID or an IP that is reserved twice now name both rows of the reservations list ("reservation #45: ... is duplicated, reservation #12 already has it"). The message about a duplicated IP had no row number at all.
- Several empty reservation rows are no longer also reported as a duplicated IP.

## 2.6.19
- Web UI dependency updated: fastapi 0.168.4 -> 0.168.5 (faster route matching). No change in behaviour.

## 2.6.18
- The reservations list shows a number in front of each row: the one an error message uses ("reservation #12"), so the faulty row is easy to find in a long list.

## 2.6.17
- Filter boxes: a device no longer disappears from the list for a moment while the last part of its MAC address is typed with `-` as the separator or with leading zeros left out (`0C-A6-4C-E0-E3-3` on the way to `...-30`). A reservation that was typed without separators and not saved yet is found as well.

## 2.6.16
- The filter boxes for reservations and leases also find a MAC address/DUID typed without its leading zeros: `0E:a:b:c:d:e` finds `0e:0a:0b:0c:0d:0e`. The Leases filter also accepts `-` as the separator, or no separators from four digits on, as the reservations filter already did.

## 2.6.15
- The reservations list on the IPv4 and IPv6 tabs has a filter box: type part of a MAC address/DUID, IP or hostname to show only the matching rows (four or more digits of a MAC/DUID also match without separators). Hidden rows are still saved.

## 2.6.14
- Web UI dependencies updated: fastapi 0.168.3 -> 0.168.4 and starlette 1.10.0 -> 1.11.2. Starlette now anchors route matching to the true end of the path, so a request path ending in an encoded newline no longer matches a route. No change in normal use.

## 2.6.13
- Web UI dependencies updated: fastapi 0.168.1 -> 0.168.3 and opentelemetry-api 1.46.1 -> 1.46.2. No change in behaviour.

## 2.6.12
- Web UI dependency updated: uvicorn 0.57.0 -> 0.58.0. No change in behaviour.

## 2.6.11
- PyYAML 6.0.4 -> 6.0.5: fixes a merge-key regression from 6.0.4 and limits base-60 integer parsing (CVE-2026-142207). The import of old DHCP server settings already read such numbers as text, so it was not affected in normal use. No change in behaviour.

## 2.6.10
- Web UI dependencies updated: fastapi 0.167.0 -> 0.168.1 and uvicorn 0.56.0 -> 0.57.0. No change in behaviour.

## 2.6.9
- Web UI dependencies updated: fastapi 0.165.2 -> 0.167.0 and idna 3.21 -> 3.22. No change in behaviour.

## 2.6.8
- Web UI dependencies updated: fastapi 0.165.1 -> 0.165.2 together with opentelemetry-api 1.45.3 -> 1.46.1 (the two only work together), and uvicorn 0.55.0 -> 0.56.0. No change in behaviour.

## 2.6.7
- Web UI dependencies updated: fastapi 0.165.0 -> 0.165.1 and idna 3.20 -> 3.21. No change in behaviour.

## 2.6.6
- Web UI dependency updated: opentelemetry-api 1.45.2 -> 1.45.3 (only the tracing API, which stays unused). No change in behaviour.

## 2.6.5
- Web UI dependency updated: uvicorn 0.54.0 -> 0.55.0. No change in behaviour.

## 2.6.4
- Dependency of the import from the DHCP server app updated: PyYAML 6.0.3 -> 6.0.4. No change in behaviour.

## 2.6.3
- Web UI dependency updated: pydantic 2.14.3 -> 2.14.4, which fixes the memory problems of the JSON parser that pydantic 2.14.3 brought in. No change in behaviour.

## 2.6.2
- Web UI dependencies updated: fastapi 0.162.2 -> 0.165.0, annotated-doc 0.0.5 -> 0.0.7. No change in behaviour.

## 2.6.1
- Logs: Kea no longer writes a line for every command the app sends it (one every ten seconds while the Leases tab was
  open), which pushed the useful lines out of the log. Problems with commands are still logged.
- Fix: the **Copy** button for a new API token did nothing when Home Assistant is opened over plain `http://` (browsers
  only offer the modern clipboard there on HTTPS), and it was easy to miss that it had failed. It now copies in that case
  too, and if the browser refuses, the token is selected and a notice says to press Ctrl+C / Cmd+C.
- Documentation: the guide said that individual DHCP requests are not logged. They are (Kea 3.0 writes a few lines for
  every request it answers), which is the first thing to look at when a device gets no address.

## 2.6.0
- A new installation no longer starts the DHCP server by itself. Before, starting the app on a machine with an `eth0`
  interface served the example subnet 192.168.1.0/24 at once, which on such a network meant a second DHCP server before
  you had configured anything. Now Kea is started by your first **Save & apply**; until then a notice says so. Installations
  that have saved settings are not affected. (If you never saved anything in the Web UI, click **Save & apply** once after
  updating.)
- Fix: importing from the DHCP server app misread unquoted values the way old YAML does. A MAC address made only of
  digits (such as `10:20:30:40:50:11`) was taken for a number and the device skipped, and a device named `yes`, `on` or
  `0123` got another name. They are read as written now.
- Fix: the Web UI no longer overwrites a change it has not seen. If the settings were changed somewhere else (another
  browser window, or the API) after the page loaded them, Save & apply is refused and tells you to reload.
- Fix: a mistyped address such as `999.1.1.1` or `192.168.1` was accepted as an NTP host name; it is refused now. At most
  16 NTP addresses are sent to clients (many host names could exceed what a DHCP option holds).
- API: at most 20 proposals can wait for a decision (a token could fill the disk before); the list of changes a person
  approves now shows the values of custom options, prefix delegation pools and the content of a new subnet instead of just
  "changed"; `POST /v1/ntp/check` needs the `propose` scope, because it sends requests to hosts the caller names.
- NTP check: host names are looked up side by side (a dead DNS server no longer multiplies the wait), and a closed port is
  reported at once.

## 2.5.0
- New: an HTTP API for scripts and AI agents (Settings tab, **API access**; off by default). Tokens with scopes (a new token can
  only read), a dry run that uses Kea's own configuration test, small named operations (add or change a reservation, pools,
  lease times ...), and **proposals**: a change that an agent proposes waits under **Pending changes** until you approve it.
  Every applied change is saved as a version (**Settings versions**, **Roll back**). Calls are rate limited and logged, and
  text from the network (host names, logs) is marked as untrusted. See `docs/agent-api.md`.

## 2.4.0
- The app now talks to Kea through Kea's own control channel (a unix socket inside the container, never reachable from the
  network): **Delete** on the Leases tab removes the lease without stopping Kea, the Leases tab reads the leases from Kea
  itself, and Save & apply reloads with `config-reload`, so a configuration Kea refuses is reported with Kea's own message at
  once. If the channel does not answer, the app falls back to the old ways (editing the lease file, SIGHUP). Needs the Alpine
  package `kea-hook-lease-cmds`, now part of the image.
- The app has an icon and a logo: the Kea logo as ISC publishes it (see THIRD_PARTY_NOTICES.md).
- First start on a machine without an `eth0` interface (for example `enp3s0`): the app no longer shows a red "Kea problem"
  because the default `eth0` does not exist. It uses the interface of the default route and waits, with a notice, until you
  click **Save & apply** for the first time; nothing is served before that. An interface name you typed yourself is never replaced.

## 2.3.1
- Importing from the DHCP server app: an entry listed twice with the same MAC address and the same address is kept once
  and reported as a notice, not as an error.

## 2.3.0
- Leases tab: tick several devices and click **Reserve selected** to turn their current addresses into reservations in
  one go. Devices with a private (random) MAC address are not ticked by default. A lease's hostname that is not a valid
  name is left out of the reservation (before, it could make saving fail).

## 2.2.0
- Coming from the "DHCP server" app (ISC dhcpd)? Settings tab > **Import from the DHCP server app** converts its
  options (networks, devices, DNS, NTP, domain, lease times) into the editor and reports what could not be carried
  over. See "Moving from the DHCP server app" in the guide.
- NTP servers can be host names (IPv4). The app looks them up when you save and every hour, checks that each address
  really answers as a time server, and sends only those; Kea is reloaded only when the list changes. New buttons:
  **Check NTP servers**, **Use this machine**, **Refresh addresses now**.
- DHCPv6 can send NTP servers too (addresses, multicast addresses or host names).
- New settings: **Answer clients that ask for an unknown address**, **Allow several devices to share one IP**, and a
  per-subnet **Maximum lease time**.
- A MAC address may be written with one digit per part (`b0:a7:32:6:a5:18`), and reserved device names may contain
  underscores.
- New runtime dependency: PyYAML (reads the old app's options).

## 2.1.8
- The project is released under the MIT License, with a list of the third-party software the app uses and
  their licenses (`THIRD_PARTY_NOTICES.md`), a security policy and issue forms.
- Fix: the Leases tab and Delete lost leases about an hour after start. Kea tidies its lease file every hour and moves
  the old state to `.1`/`.2` files; those are now read too (in Kea's own load order).
- Fix: Save & apply now watches Kea for a moment after applying. If Kea stops, or rejects a reload, even though its
  configuration test passed, the previous configuration is restored and the problem is shown. Before, the Web UI reported
  success and the broken setting stayed saved. (A configuration that fails Kea's own test, such as a network interface
  that does not exist, was already refused before anything was changed.)
- Fix: for IPv6 leases the identifier is the DUID (Reserve used the MAC address when Kea had recorded one), and delegated
  prefixes are shown with their length and cannot be reserved as addresses.
- Fix: a damaged `settings.json` no longer crashes the app on start-up or on import; a section that cannot be read is
  treated as having no subnets.
- Fix: a Kea that has only just started is restarted instead of reloaded (a reload signal sent too early would kill it);
  deleting a lease no longer starts a daemon that was stopped; importing a file without a `global` section keeps the
  current interface instead of the app's initial one.
- Security: the Web UI no longer takes the caller's address from `X-Forwarded-For`, so another process on the same host
  cannot pass itself off as the Supervisor; the JSON content type must match exactly, and chunked request bodies are refused.
- Web UI: the messages after saving say what really happened (DHCPv6 started or stopped, Kea restarted or reloaded); the
  form is locked while a save is running; the log view no longer shows lines twice after changing the filter.

## 2.1.7
- Wording: Home Assistant now calls add-ons "apps" (since 2026.2), so the Web UI, the documentation, the log
  messages and the repository name say "app". The documented install steps now use the current menu names
  (Settings > Apps > Install app > Repositories). Settings, data and behaviour are unchanged.

## 2.1.6
- Requires Home Assistant 2026.7.0 or newer (`homeassistant` in `config.yaml`). The add-on stores its data with the
  `app_config` mapping, which older Supervisors silently do not mount, so settings and leases would be lost on every
  restart. Older versions are no longer offered the add-on.

## 2.1.5
- Documentation: a full user guide (quick start, every setting explained, using each tab, IPv6 notes, troubleshooting) in the add-on's Documentation tab and the README.

## 2.1.4
- Removed the Traditional Chinese (`zh-Hant`) translation of the configuration options; the add-on is English only.

## 2.1.3
- Reproducible builds: every Python dependency of the Web UI, transitive ones included, is now pinned in
  `requirements.txt` (previously only two packages were pinned), except `pydantic-core`, which pydantic pins itself.
  No functional change.

## 2.1.2
- Fix: Kea 3.0 refused to start because lease files were outside its default directory
  (`invalid path specified: '/config/kea', supported path is '/var/lib/kea'`). The directory is now
  passed with `KEA_DHCP_DATA_DIR`, the variable Kea 3.x actually reads (`KEA_LEASE_DIR` does not exist).
- `run.sh` uses `with-contenv` so the container environment reaches the Web UI.

## 2.1.1
- Fix: remove `NET_BIND_SERVICE` from `privileged` (not a valid Supervisor capability; it made the app
  fail validation). Binding UDP 67/547 does not need it.
- Store settings and leases in the app's own config directory (`app_config`) instead of Home Assistant's
  `/config`. Warn in the Web UI if that storage is not mounted.
- Dockerfile: explicit `FROM` and the required `io.hass.*` labels. Marked as `stage: experimental`.

## 2.1.0
- Web UI: multiple pools per subnet, domain name, search domains, NTP servers, custom DHCP options,
  DHCPv6 prefix delegation, lease filter/sort/reserve/delete, live logs, settings export/import.
- Applying settings reloads Kea (SIGHUP) instead of restarting it where possible.
- Interface and DHCPv6 can be changed in the Web UI; the Configuration tab values are initial defaults.
- English UI.

## 2.0.0
- Ingress Web UI (FastAPI) for subnets, pools and static reservations.
