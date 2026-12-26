# User guide


## Getting started

App Base is the platform the products are built on. On its own it gives you sign-in with multi-factor authentication, a Team Workspace, monitoring of the application itself, configuration, user administration and an audit log. A product adds its own tabs between Home and Team Workspace. This guide walks through the platform tabs.

### Signing in

![The sign-in page](images/login.png)

- Type the user name and password your administrator gave you. After a few wrong attempts the page asks for a picture captcha (type the characters you see; the refresh button draws a new picture), and after more the address is locked for a while: the sign-in button counts down the seconds until you may try again.
- The first time you sign in with a password set by an administrator, the application makes you choose your own. A password needs 10–24 characters with an upper-case letter, a lower-case letter, a digit and a symbol, must not contain your user name, must not be a common password and must not repeat one of your recent passwords.
- You may stay signed in on as many computers as you like. Each new sign-in is written to the Logs tab with its IP address, so you can spot a sign-in that was not you.
- "Remember this device" keeps you signed in on this browser; it stops working when your password changes.

### Multi-factor sign-in (authenticator app)

With multi-factor sign-in, a code from an authenticator app on your phone is asked after the password, so a stolen password alone is not enough. Any app that shows 6-digit codes works: Google Authenticator, Microsoft Authenticator, Authy, 1Password and similar.

- Turn it on: Team Workspace › Me & settings › Profile › Sign-in security › Set up. Scan the QR code with the app (or type the key shown under it), enter the 6-digit code the app shows and press Turn on.
- You then get 10 recovery codes, shown once. Copy or download them and keep them away from the phone. Each one signs you in once instead of the app, if the phone is lost.
- Signing in: after the password, type the current code from the app (or a recovery code) and press Verify and sign in. Five wrong codes end the attempt and count as failed sign-ins.
- New recovery codes: the same card, with a code from the app; the old recovery codes stop working.
- Turning it off needs your password and a code. When your administrator requires multi-factor sign-in for your account, it cannot be turned off; ask the administrator to reset it if you lost your phone.
- If the administrator requires it and you have not set it up yet, the set-up appears right after your next sign-in, before the application opens.

### The shell: navigation, top bar and status bar

- Left rail: the tabs. Hover to see the names; resting the mouse on a tab for a moment opens it, no click needed (this works for every row of tabs in the application, and touch screens keep tap-to-open). Tabs are real links: Ctrl/Cmd-click, middle-click or the browser's right-click menu opens a tab in a new browser tab. Drag a tab (or Alt+↑/↓) to reorder them; the order is remembered.
- Top bar: Personalise (the sparkle button), your profile and sign-out. The Quick tour and the language switch are in Personalise › General (the sign-in page has its own language switch). Role badge: ADMIN or USER.
- Pop-up notices appear at the top-right (top-left in Persian): the same message never stacks, at most three show at once, and each closes by itself or with its × button.
- Your role can change while you work: when an administrator promotes or demotes you, the tabs appear or disappear at once without signing in again.

## Home

![Home: people, sign-ins, system health and recent activity](images/home.png)

- The cards show how many people have accounts, who is online, sign-ins of the last 24 hours and how many accounts use two-step sign-in.
- System says whether the database and cache answer and when the newest backup was taken. Needs attention lists the newest warnings and critical events of the audit log; Your recent activity lists your own events.
- A product can add its own block at the top of Home (for example recent work or quick actions).

## Team Workspace

Seven sections in one row of tabs at the top: Overview, Chat, Groups & members, Library, Discussions, Notifications and Me & settings. Items are shared per user or per group with explicit rights; roles are Admin, Maintainer, Tester, Analyst and Viewer, and Tester and above can share.

![Team Workspace overview](images/team.png)

![Library: shared files, reports and configurations](images/team_library.png)

Sharing: every Share button (the platform's and the product's) opens one dialog and sends a copy to the library of a group. A copy is stored with its owner; secrets such as passwords are removed on the server before the copy is stored.

## Sharing with a team

Every Share button opens one dialog and sends a copy to the library of a group. A copy is stored on the server; the original is never changed.

## Monitoring (administrators)

![Monitoring, Live: the backend's own health checks (history, per-container figures and alerts appear when the monitoring services run)](images/monitoring.png)

- Container status comes through a read-only proxy; a one-shot container that finished with code 0 is shown as "completed ✓".
- Every chart has a small (i) icon whose tooltip says what the chart shows. Grafana (https://<server>/grafana/) is available when the monitoring profile is switched on.

## Configuration (administrators)

### Settings

![Configuration › Settings: the settings in plain words, in groups, with their value and a Change button](images/cfg_system.png)

The settings an administrator may change while the application runs, in four groups:

| Group | Setting | Default |
|---|---|---|
| Sign-in | Two-step sign-in required for: nobody, administrators, or everyone | nobody |
| | hCaptcha site key and secret key: empty uses the built-in picture captcha after failed sign-ins | empty |
| Team Workspace storage | Storage per person; largest shared file | 10,240 MB; 64 MB |
| Backups | Time between automatic backups; recent backups kept; daily and manual backups kept for; backups made before updates kept; size limit of all backups | 6 hours; 8; 30 days; 5; 50 GB |
| Audit log | Audit events kept for | 90 days |

- Each row says what the setting does, its current value, whether it is still the default, when a change takes effect and who changed it last. The small grey name (for example `BACKUP_INTERVAL_HOURS`) is the setting's technical name.
- **Change** opens a dialog made for the kind of value: a choice, a number with its unit and allowed range (a value outside it cannot be saved), a line of text, or a secret (never shown again once saved). **Use the default** puts the default back.
- A saved value is checked again on the server, stored in the database, written to the audit log, announced to the other administrators and applied on every backend within about a second. **Check all backends** confirms that every running backend uses the current values.
- Install settings are not here: the database and Redis addresses, the host name, TLS certificates and resource sizes are set on the server (`docker/.env`, `./manage.sh`), because the application needs them before it can start and a wrong value could not be fixed from this page. See [Configuration](CONFIGURATION.md).

### Secrets

![Configuration › Secrets: status only, never values](images/cfg_secrets.png)

The passwords and keys of the stack (database password, Redis password, encryption key, backup passphrase, Grafana administrator password): for each, which services use it, whether this backend can see it, its length, a short fingerprint to check that every service holds the same one, whether it looks weak, and the command that changes it on the server. Values are never shown.

## Admin Panel (administrators)

![Admin Panel: users, roles, status and actions](images/admin.png)

- Create, edit, deactivate and delete users; set the role to User or Admin. A role change applies at once to the person's open sessions: their tabs appear or disappear without a new sign-in and the change is written to the audit log.
- An admin password reset forces the person to choose a new password at the next sign-in and ends all their sessions. Deactivating a user ends their sessions immediately.
- Administrators can be signed in on many computers; their sign-ins and those of other administrators are visible in the Logs tab.
- **Tabs**: the Tabs button in a person's row (also in the row's right-click menu) opens a switch for each main tab they may be given. Save applies at once in their open sessions (the screen moves to a tab they still have) and the server refuses the requests of a tab that is off. The button shows how many tabs are off. Home is always on, administrators always have every tab, and one tab always stays on.

![Tabs of one person: a switch per tab](images/admin_tabs.png)

## Logs

![Logs: the audit trail with newer/older paging](images/logs.png)

- Everyone sees their own events: sign-ins (with IP), "signed in from another system" notices, password changes and logouts.
- Administrators see every user's events, including failed sign-ins and lockouts, user changes (created, updated, role changed, deactivated, deleted), changes to the settings and the sign-ins of other administrators.
- Choose to show the last 10, 20, 50 or 100 entries; Newer / Older buttons page through the history.

## Personalise, profile, tour and language

![Personalise: Look, Pointer and General](images/personalise.png)

- Look: colour mode (Auto, Light, Dark), colour theme, accent, fonts (interface, headings, numbers) and text size. Pointer: pointer style, 34 picture pointers, click animations, size and pointer effects. General: visual effects, motion, density, language and layout reset.
- General > Tab switching: how long the pointer rests on a main tab or a sub-tab before it opens (defaults 286 ms and 182 ms; 0 opens at once). The pages of Personalise themselves open on hover.
- Settings are stored in this browser for your account and change nothing about what the system does.
- Quick tour: Personalise > General > Start the quick tour runs a step-by-step tour of the whole app and of the tab you are in (every step points at the real control). Persian: the interface, the tour and the tooltips are translated and the text reads right-to-left.

## Troubleshooting for users

| Symptom | What to try |
|---|---|
| "Invalid credentials" at sign-in | Check caps lock and the user name. After several failures a captcha appears and the address can be locked for a while. Ask an administrator to run `./manage.sh login-check <user>` to see why. |
| "A required service is restarting" (HTTP 503) | Wait 5–10 seconds; the application recovers by itself. If it stays, tell an administrator. |
| A tab shows an error box | Hard-refresh (Ctrl+Shift+R). If it persists, send the administrator the tab name and what you clicked. |
