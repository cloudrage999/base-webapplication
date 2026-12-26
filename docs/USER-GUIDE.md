# User guide


## Getting started

App Base is the platform the products are built on. On its own it gives you sign-in with multi-factor authentication, a Team Workspace, server monitoring and remote access, configuration, user administration and an audit log. A product adds its own tabs between Home and Team Workspace. This guide walks through the platform tabs.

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

## Remote Access

Remote Access opens the servers an administrator shared with you in the browser, like Apache Guacamole: a terminal (SSH) and the files (SFTP) of Linux servers of any distribution, and the desktop of Windows (RDP) and VNC machines. Nothing is installed on your computer, and you never see the server passwords: the connection uses the credentials stored for the server. The tab appears when at least one server is shared with you (administrators always see it).

> **Note.** Remote Access is now part of Monitoring > Infrastructure (after Servers) and is used by administrators. The grants of the Access view stay as they are.

![Remote Access: one card per server, with a button for each way you may open it (Terminal, Files, Desktop)](images/remote_home.png)

- Each session opens as a tab next to Servers and keeps running while you look at another tab; the × on the tab closes it.
- Terminal: click inside to type; Ctrl+Shift+V pastes. The Files button in the terminal toolbar opens the files of the same server beside it, and files dropped on the terminal are uploaded into the folder that panel shows.
- Files: browse, upload by dragging files in (with progress, and a question before an existing file is replaced), download with a double-click, create folders, rename and delete. The largest upload is shown under the list (2 GB by default).
- Desktop (Windows / VNC): the picture scales to the window; click it to type. The toolbar has Ctrl+Alt+Del, a clipboard panel (paste text to send it, copy what the server put on its clipboard), full screen and the frame rate. Files dropped on the desktop appear in the product's drive inside the Windows session; copying files out of it is blocked.
- Shortcut letters of the application are not taken from a terminal or desktop that has the keyboard, so every key reaches the server.
- If a server card has an end date (“access until …”), the access stops by itself at that time. Every session, upload and download is written to the audit log.

### Moving files: drag and drop

- From your computer to a server: drag files onto a Files panel, a terminal, or a Windows desktop (it lands in the session drive).
- From a server to your computer: drag a file out of the Files panel onto your desktop or a folder (Chrome and Edge), or double-click it to download.
- Between two servers: drag a file from the Files panel of one server onto the Files panel of another, or open Transfer files (two panes side by side, a server in each). The file goes straight from server to server; the browser only shows the progress.
- Within one server: drop a file on a folder to move it there. A file with the same name is never replaced without asking.
- You need the Files right on both servers. Every copy and move is written to the audit log with its size and speed.

> **Note.** A button is greyed out when it cannot work right now: remote sessions are switched off, the SSH host key of the server is not approved yet, or the desktop gateway (guacd) is not answering. The page says which.

## Monitoring (administrators)

![Monitoring, Live: the backend's own health checks (history, per-container figures and alerts appear when the monitoring services run)](images/monitoring.png)

- Container status comes through a read-only proxy; a one-shot container that finished with code 0 is shown as "completed ✓".
- Every chart has a small (i) icon whose tooltip says what the chart shows. Grafana (https://<server>/grafana/) is available when the monitoring profile is switched on.

### Infrastructure: servers, processes, services and logs

The Infrastructure sub-tab watches any Linux server, from current distributions down to CentOS 5, with nothing installed on it: each reading is one short shell command over SSH (or locally for "This server"). A server whose page is open is read every 2 seconds; the others at their own interval (15 s by default).

![Infrastructure: one card per server with CPU, memory and disk, a CPU trend, traffic and state](images/infra.png)

- Add server: choose "A server over SSH" (host, port, user, password or private key) or "This server". Test connection checks each stage (name lookup, port, SSH handshake, login, reading /proc) and says exactly which one failed and why.
- Host key: the first test shows the server's SSH key fingerprint; monitoring starts only after you tick "I trust this key". A different key later stops the server with "Host key changed" until an administrator approves it again.
- Compatibility: Modern (default) uses only current algorithms. Legacy server also allows the old ones (SHA-1 key exchange, ssh-rsa, CBC ciphers) for that server only; use it when the test says no algorithm is in common.
- Server views: Overview, Processes, Services (systemd or SysV: state, status text, start / stop / restart), Storage (space, inodes, disk busy %), Network (interfaces, TCP states, listening ports), Logs (system journal, kernel messages, the usual log files and paths an administrator adds; follow and filter) and Terminal.
- Alerts: built-in rules (unreachable, CPU, memory, disk, inodes, swap, load per core, I/O wait, failed services) fire after the value stays past the threshold for the given time and clear after two good readings; edit them in Alerts > Alert rules and acknowledge firing ones.
- Actions are off until enabled in Infrastructure > Settings: sending signals to processes, starting and stopping services, and the interactive terminal (SSH servers only). Every action and terminal session is written to the audit log.
- Long-term history of every server is also in Grafana (dashboard "infrastructure (servers)").

### Access control for Remote Access

Infrastructure > Access decides who reaches which server and how. People can only open servers listed here, with the stored credentials, and cannot type an address of their own: there are no tunnels and no port forwarding, so the application cannot be used to get around your firewall.

![Access: how access works, the networks for everyone, live sessions with End, and the grant matrix (person × server)](images/ra_access.png)

- Click a cell to give a person Terminal, Desktop (RDP / VNC) and Files on that server, optionally until a date; clear everything to remove the access. With a desktop, two more rights can be ticked: Clipboard (copy and paste text between the person's computer and the desktop) and Drop files (put files into the session drive of a Windows desktop). Both are off unless ticked. Copying files out of a desktop, printing and the microphone are never possible. The change applies to the next connection, and an open session stops when its access is removed.
- Networks for everyone (allowed_networks): sessions may only go to addresses inside these networks; empty means no limit. Administrators are bound by it too.
- Networks per person: a narrower list for one person (shown under the name). Every address the server name resolves to must be inside both lists, checked at each connection; the desktop connection is pinned to the address that was checked, and a server reached through a jump host also needs the jump host inside the networks for everyone.
- Live sessions lists every terminal and desktop open right now (person, server, kind, how long); End stops one within about 2 seconds and the person sees why. Open sessions are also re-checked: removing the access, changing networks, turning remote sessions off or disabling the server ends them at once, and an end date ends them within 15 seconds.
- Remote sessions as a whole are switched on and off in Infrastructure > Settings (“Remote sessions”); “Record desktop sessions” keeps a recording of every Windows / VNC session in the gateway volume. “When access cannot be checked” says how long an open session may go on while its access cannot be checked (the database or name resolution not answering) before it is closed for safety; “Open a session only when” says whether a session may start when its opening cannot be written to the audit log.

Adding a Windows machine: choose Windows, tick Remote Desktop (RDP), fill the host, user (DOMAIN\user or user), password, port (3389) and, if needed, the domain and security mode (Any, NLA, TLS, RDP). Windows and VNC machines are reached, not monitored; a Linux server can be reached only (monitoring off) or both.

## Configuration tab: system settings and infrastructure secrets

![Configuration › System: every runtime setting with its effective value](images/cfg_system.png)

![Configuration > Infrastructure secrets: status only, never values](images/cfg_secrets.png)

- Configuration > System lists every runtime setting (session rules, MFA policy, captcha, backup retention, audit retention, workspace quotas and so on) with its effective value, where it comes from (default, environment or database), who changed it last and when it applies. Use the pencil to change one.
- Every value is validated on the server before it is stored: a number must be a whole number inside its allowed range, a switch must be true or false, an unknown key is refused. A refused value shows the reason in a message and nothing is saved. Secret settings (such as the captcha secret key) are stored encrypted, shown empty and never returned.
- A saved value is stored in the database, written to the audit log (event "config changed", warning level), announced to the other admins and applied on every backend; the note after saving says when ("at once", "on the next backup run" and so on). The "N/N backends in sync" chip and the Verify on all backends button compare a fingerprint of the settings on every backend process: if one is behind, the chip turns amber.

## Admin Panel (administrators)

![Admin Panel: users, roles, status and actions](images/admin.png)

- Create, edit, deactivate and delete users; set the role to User or Admin. A role change applies at once to the person's open sessions: their tabs appear or disappear without a new sign-in and the change is written to the audit log.
- An admin password reset forces the person to choose a new password at the next sign-in and ends all their sessions. Deactivating a user ends their sessions immediately.
- Administrators can be signed in on many computers; their sign-ins and those of other administrators are visible in the Logs tab.
- Tab access: a grid of people and main tabs; a click hides or shows one tab for one person, saved at once and applied in their open sessions (the screen moves to a tab they have). Administrators always see every tab, and one tab always stays visible.

## Logs

![Logs: the audit trail with newer/older paging](images/logs.png)

- Everyone sees their own events: sign-ins (with IP), "signed in from another system" notices, remote sessions, password changes and logouts.
- Administrators see every user's events, including failed sign-ins and lockouts, user changes (created, updated, role changed, deactivated, deleted), System Configuration changes and the sign-ins of other administrators.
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
