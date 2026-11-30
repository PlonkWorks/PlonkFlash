"""
plonkflash-admin: the few things done by hand, on grendle, through `docker exec`.

    A = docker exec plonkflash python -m app.admin

    Projects
    $A project add --id plonkwave --name PlonkWave --chip ESP32-S3 --board m5stack-cores3 \
                   --description "Internet radio for the M5Stack CoreS3" [--private]
    $A project list
    $A project visibility --id plonkadventure private          (or public)

    People
    $A invite --name aaron --admin                 the FIRST admin: prints a link; open it, set a
                                                   password, then turn on TOTP on /account
    $A invite --name merry --grant plonkadventure  a friend, who sees that private project
    $A invite list | $A invite revoke --id 3
    $A user list
    $A user reset --name merry                     lost password or phone: switches both off NOW
                                                   and prints a link to set a new password
    $A user off --name merry | $A user on --name merry
    $A grant add --user merry --project plonkadventure | $A grant remove ...

    Status tokens (a PRIVATE project's release gate asks "is version X published?" with one)
    $A token add --project plonkadventure --note "PlonkAdventure-client secret"   prints it ONCE
    $A token list | $A token revoke --id 2

Projects are added here, never by publishing: a release can only land on a project that
already exists, with the chip and board it was registered with. Links are printed, never sent:
the site sends no email (PLAN.md section 8). Everything here goes to the audit log as "admin".
"""
import argparse
import sys

from plonkmanifest import BOARD_RE, CHIP_RE, PROJECT_RE

from app import accounts, config, db, status_tokens

WHO = "admin"       # the audit log's "who" for everything done with this tool


def project_add(args, settings):
    for value, pattern, what in ((args.id, PROJECT_RE, "--id: 1-32 of a-z 0-9 -"),
                                 (args.chip, CHIP_RE, "--chip: like ESP32-S3"),
                                 (args.board, BOARD_RE, "--board: 1-48 of a-z 0-9 -")):
        if not pattern.fullmatch(value):
            sys.exit(f"refused: {what} (got {value!r})")
    visibility = "private" if args.private else "public"
    with db.session(settings.database) as c:
        if db.get_project(c, args.id):
            sys.exit(f"refused: project {args.id} already exists")
        c.execute("INSERT INTO projects (id, name, description, chip, board, visibility, created) "
                  "VALUES (?, ?, ?, ?, ?, ?, ?)",
                  (args.id, args.name, args.description, args.chip, args.board, visibility, db.now()))
        db.audit(c, "admin", f"added project {args.id} ({args.chip} / {args.board}, {visibility})")
    print(f"added {args.id}: {args.name}, {args.chip} / {args.board}, {visibility}")


def project_list(_args, settings):
    with db.session(settings.database) as c:
        rows = c.execute(
            """SELECT p.id, p.name, p.chip, p.board, p.visibility, c.version AS stable
                 FROM projects p LEFT JOIN channels c ON c.project_id = p.id AND c.name = 'stable'
                ORDER BY p.id""").fetchall()
    if not rows:
        print("no projects yet")
    for r in rows:
        print(f"{r['id']:<20} {r['name']:<20} {r['chip']:<10} {r['board']:<20} {r['visibility']:<8} "
              f"stable: {r['stable'] or '-'}")


def project_visibility(args, settings):
    with db.session(settings.database) as c:
        accounts.set_visibility(c, args.id, args.visibility, WHO)
    print(f"{args.id} is now {args.visibility}")


def print_link(what, link):
    print(f"{what}\n\n    {link.url}\n\nIt works once, until {link.expires} (UTC). Send it to them yourself.")


def invite_new(args, settings):
    with db.session(settings.database) as c:
        link = accounts.create_invite(settings, c, args.name, WHO, is_admin=args.admin, projects=args.grant)
    extras = (" as admin" if args.admin else "") + (f", with {', '.join(args.grant)}" if args.grant else "")
    print_link(f"Invite #{link.invite_id} for {args.name.lower()}{extras}:", link)
    if args.admin:
        print("After setting the password: /account → Turn on TOTP. Admin powers need it.")


def invite_list(_args, settings):
    with db.session(settings.database) as c:
        rows = accounts.open_invites(c)
    if not rows:
        print("no open invites")
    for r in rows:
        print(f"#{r['id']:<4} {r['kind']:<6} {r['name']:<20} {'admin' if r['is_admin'] else '':<6} "
              f"by {r['created_by']}, expires {r['expires']}")


def invite_revoke(args, settings):
    with db.session(settings.database) as c:
        accounts.revoke_invite(c, args.id, WHO)
    print(f"invite #{args.id} revoked")


def user_list(_args, settings):
    with db.session(settings.database) as c:
        users = accounts.users_overview(c)
    if not users:
        print("no accounts yet")
    for u in users:
        flags = [f for f, on in (("admin", u["is_admin"]), ("TOTP", u["has_totp"]), ("OFF", u["disabled"]),
                                 ("reset-pending", not u["has_password"])) if on]
        print(f"{u['name']:<20} {' '.join(flags):<28} projects: {', '.join(u['projects']) or '-'}")


def user_reset(args, settings):
    with db.session(settings.database) as c:
        link = accounts.create_reset_link(settings, c, args.name, WHO)
    print_link(f"{args.name.lower()}'s password and TOTP are off, and they're logged out everywhere. Reset link:", link)


def user_on_off(args, settings):
    with db.session(settings.database) as c:
        accounts.set_disabled(c, args.name, args.action == "off", WHO)
    print(f"{args.name.lower()} is switched {args.action}")


def grant_change(args, settings):
    with db.session(settings.database) as c:
        if args.action == "add":
            accounts.grant(c, args.user, args.project, WHO)
        else:
            accounts.ungrant(c, args.user, args.project, WHO)
    print(f"{args.user.lower()}: {'+' if args.action == 'add' else '-'} {args.project}")


def token_add(args, settings):
    with db.session(settings.database) as c:
        token_id, token = status_tokens.create(c, args.project, WHO, args.note)
    print(f"Status token #{token_id} for {args.project}. It's shown this ONCE: copy it now.\n\n    {token}\n\n"
          f"Put it in the firmware repo as the Actions secret PLONKFLASH_STATUS_TOKEN.\n"
          f"It can only ask whether a version of {args.project} is published.")


def token_list(_args, settings):
    with db.session(settings.database) as c:
        rows = status_tokens.listing(c)
    if not rows:
        print("no status tokens")
    for r in rows:
        state = f"REVOKED {r['revoked_at']}" if r["revoked_at"] else "live"
        print(f"#{r['id']:<4} {r['project_id']:<20} {state:<28} by {r['created_by']}, {r['created']}  {r['note']}")


def token_revoke(args, settings):
    with db.session(settings.database) as c:
        status_tokens.revoke(c, args.id, WHO)
    print(f"status token #{args.id} revoked")


def main(argv=None):
    p = argparse.ArgumentParser(prog="plonkflash-admin")
    sub = p.add_subparsers(dest="what", required=True)
    proj = sub.add_parser("project").add_subparsers(dest="action", required=True)
    add = proj.add_parser("add", help="register a firmware project")
    add.add_argument("--id", required=True)
    add.add_argument("--name", required=True)
    add.add_argument("--chip", required=True)
    add.add_argument("--board", required=True)
    add.add_argument("--description", default="")
    add.add_argument("--private", action="store_true", help="only for accounts it's granted to")
    add.set_defaults(run=project_add)
    proj.add_parser("list").set_defaults(run=project_list)
    vis = proj.add_parser("visibility", help="make a project public or private")
    vis.add_argument("--id", required=True)
    vis.add_argument("visibility", choices=("public", "private"))
    vis.set_defaults(run=project_visibility)

    inv = sub.add_parser("invite", help="invite links: new accounts")
    inv.add_argument("--name", help="the account name they'll log in with")
    inv.add_argument("--admin", action="store_true", help="an admin account (needs TOTP to act as admin)")
    inv.add_argument("--grant", action="append", default=[], metavar="PROJECT",
                     help="a private project they get (repeat for more)")
    inv.set_defaults(run=invite_new)
    inv_sub = inv.add_subparsers(dest="action")
    inv_sub.add_parser("list").set_defaults(run=invite_list)
    rev = inv_sub.add_parser("revoke")
    rev.add_argument("--id", type=int, required=True)
    rev.set_defaults(run=invite_revoke)

    usr = sub.add_parser("user", help="accounts").add_subparsers(dest="action", required=True)
    usr.add_parser("list").set_defaults(run=user_list)
    for action, text in (("reset", "lost password or phone: a reset link"),
                         ("off", "switch an account off (logged out everywhere)"), ("on", "switch it back on")):
        cmd = usr.add_parser(action, help=text)
        cmd.add_argument("--name", required=True)
        cmd.set_defaults(run=user_reset if action == "reset" else user_on_off)

    grt = sub.add_parser("grant", help="who sees which private project").add_subparsers(dest="action", required=True)
    for action in ("add", "remove"):
        cmd = grt.add_parser(action)
        cmd.add_argument("--user", required=True)
        cmd.add_argument("--project", required=True)
        cmd.set_defaults(run=grant_change)

    tok = sub.add_parser("token", help="status tokens for private release gates").add_subparsers(dest="action", required=True)
    tadd = tok.add_parser("add", help="a new status token for one project (printed once)")
    tadd.add_argument("--project", required=True)
    tadd.add_argument("--note", default="", help="where it will live, e.g. 'PlonkAdventure-client secret'")
    tadd.set_defaults(run=token_add)
    tok.add_parser("list").set_defaults(run=token_list)
    trev = tok.add_parser("revoke")
    trev.add_argument("--id", type=int, required=True)
    trev.set_defaults(run=token_revoke)

    args = p.parse_args(argv)
    if args.run is invite_new and not args.name:
        p.error("invite needs --name (or: invite list, invite revoke --id N)")
    try:
        args.run(args, config.from_env())
    except (accounts.Refused, status_tokens.Refused) as e:
        sys.exit(f"refused: {e}")


if __name__ == "__main__":
    main()
