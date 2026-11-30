# Accounts and private projects (step 4c)

Who can see what on `flash.plonklab.com`, how people get accounts, and what to do when
someone is locked out. The code is in `server/app/`: `access.py` (the rule), `auth.py`
(passwords, sessions, CSRF, guessing limits), `accounts.py` (invites, grants, resets),
`account_pages.py` (the pages), `admin.py` (the command-line tool).

## Who sees what

|                     | logged out | friend, no grant | friend, granted | admin (TOTP on) |
|---------------------|------------|------------------|-----------------|-----------------|
| **public** project  | yes        | yes              | yes             | yes             |
| **private** project | 404        | 403              | yes             | yes             |

- **Everything** about a private project is gated: its page, the Flash button's manifest,
  every release file (factory **and** Launcher image), and its `/ota/` manifests.
  *(Aaron, 2026-11-30. PLAN.md planned public OTA images for private projects. That gets decided
  again when OTA resumes.)*
- Logged out, a private project answers like one that doesn't exist, so its name isn't given away.
- An admin account acts as admin **only once TOTP is on**. Until then it sees what a friend sees.

## The admin page: `/admin`

Everything below except adding projects can also be done at **flash.plonklab.com/admin**:
invite (with private projects ticked), give or take projects, make a project public or private,
switch accounts off and on, make reset links, revoke open links, and read the audit log. It
needs your admin account **with TOTP on**. A link it makes is shown **once**, on the page that
answers, so copy it then.

Your own account can't be switched off or reset from the page (one wrong tap would lock you out
of the page you'd need to undo it). Use the command-line tool for that.

## The command-line tool, on grendle

```bash
A="sudo docker exec plonkflash python -m app.admin"
```

The tool prints links and never sends them: the site sends no email. Send each link yourself.
Every change it makes lands in the audit log as `admin`.

### First time: your own admin account

```bash
$A invite --name aaron --admin
```

1. Open the link it prints and choose a password (12+ characters).
2. You land on **/account**. Press **Turn on TOTP**, scan the QR code with your authenticator
   app, and type the code it shows.
3. Log out and back in: it now asks for the code after the password. From now on you see every
   project, public and private.

### Invite a friend

```bash
$A invite --name merry --grant plonkadventure     # --grant again for more projects
```

The link works **once**, for **7 days**. They pick a password and they're in. To see or cancel
open invites: `$A invite list`, then `$A invite revoke --id 3`.

### Day to day

| To… | Run |
|---|---|
| list accounts and their projects | `$A user list` |
| give / take a private project | `$A grant add --user merry --project plonkadventure` / `grant remove …` |
| make a project public or private | `$A project visibility --id plonkadventure private` |
| shut an account out now | `$A user off --name merry` (logged out everywhere; `user on` undoes it) |

### Someone forgot their password or lost their phone

```bash
$A user reset --name merry
```

This switches the account's password **and** TOTP off right away and logs it out everywhere.
It prints a link (valid **2 days**, once) where they choose a new password. TOTP is off after a
reset: they can turn it on again on /account. **This is also how you get back in if you lose your
own phone.**

## Security, briefly

| Lock | How |
|---|---|
| Passwords | argon2id. 12 to 256 characters, no other rules. |
| Session | Cookie `__Host-session`: HttpOnly, Secure, SameSite=Lax, 14 days. The database keeps only a hash of it. A new one at every login. |
| TOTP | Standard 6-digit codes, ±30 s for clock drift, and each code works **once**. |
| CSRF | Every logged-in form carries a token. Forms posted from another site are refused (Origin check). |
| Guessing | 10 failed logins from one address, or 20 for one name, within 15 minutes, and logins are refused for a while. |
| fail2ban | Every login event is one line in `data/logs/auth.log` (see below). |
| Changes | Password change, reset, switching off, or turning TOTP on: other browsers are logged out. |

### The auth log (for fail2ban)

`~/apps/plonkflash/data/logs/auth.log` on grendle, one line per event:

```
2026-11-30T15:04:05Z login-failed ip=203.0.113.9 name=merry
```

Events: `login-ok`, `password-ok` (TOTP still to come), `login-failed`, `totp-failed`,
`login-throttled`, `invite-used`, `password-change-failed`. A name that isn't a valid account
name is logged as `?`, so nobody can forge a line by typing one. The file starts empty when the
app starts, and rolls over to `auth.log.1` at 1 MB. The fail2ban jail itself lives in
plonklab-ops.

## Deploying: database upgrades

A server version with a new database schema upgrades the database by itself on its first start,
in one transaction (4c: **v1 → v2**; it only adds tables, every release stays). An older server
**refuses a newer database** ("roll forward, not back").

grendle's install script (plonklab-ops `tools/grendle/plonkflash-install-*.sh`, since
plonklab-ops #58) handles both directions, with nothing to do by hand:

- **Deploy:** before the new code starts, it copies the database to
  `~/apps/plonkflash/db-copies/before-<commit>.sqlite3` (root-only).
- **`--rollback-app`:** if the deploy being undone upgraded the schema, it puts that copy back
  and keeps the newer database as `db-copies/rolled-back-<time>.sqlite3`. Anything written since
  the deploy (accounts, invites, releases) is only in the kept one. Same schema: the database is
  left alone.
