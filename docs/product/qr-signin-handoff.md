# Sign-in handoff

When a read lands on a sign-in wall, Envoy returns an authentication action
for the original link. In MCP, call `envoy_auth` with `action: "open"` and
the action ID. Envoy opens the site's page in its own local browser window.
The user enters their password or SMS code directly on the site. In the CLI,
`envoy auth open --action-id <id>` opens the same kind of visible window.

## Scan a QR code

For sites with a sign-in QR code, use `envoy_auth` with `visible: false` or
`envoy auth shot --url <link>`. Envoy publishes only the recognized QR image
or canvas from the site's sign-in page. Present it only to the user in the
current session. The saved image is refreshed while the code is visible and
removed when the sign-in ends. If no code is available, reopen the same
action with `visible: true`. Visible sign-in windows are never
captured by the login worker.

## Reuse another browser's session

The user can choose to reuse a session already active in Chrome, Edge, Brave,
Vivaldi, Chromium, or Safari. Import is off until the user enables it with
`envoy auth handoff on`. Pass the target URL and the chosen browser to
`envoy_auth` with `action: "import"`, then re-read the original link. Only the
matching site's cookies are copied to the local store. A successful import
confirms the copy. Readability is established by the follow-up read.

Envoy's own sign-in window is enabled by default. `envoy auth handoff off`
disables handoff and session attachment. Use `envoy auth clear --host <site>`
to remove saved credentials for one site.

## Verify and resume

After the user finishes, call `envoy_auth` with `action: "status"`. Envoy
checks the original URL with the reusable local browser session. Only
`verified` means the caller can continue with `envoy_read`.
`verification_failed` keeps the item paused and reports the reason.

For collection tasks, one confirmed sign-in can resume the blocked items for
the same site while retaining completed material. The
[batch acceptance scenario](auth-pause-resume.md) covers the pause, targeted retry,
and task discovery after restart.

Site or network restrictions can still block the original URL after sign-in.
A sign-in action expires after its configured wait (300 seconds by default).
