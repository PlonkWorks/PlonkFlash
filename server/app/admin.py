"""
plonkflash-admin: the few things done by hand, on grendle, through `docker exec`.

    docker exec plonkflash python -m app.admin project add --id plonkwave --name PlonkWave \
        --chip ESP32-S3 --board m5stack-cores3 --description "Internet radio for the M5Stack CoreS3"
    docker exec plonkflash python -m app.admin project list

Projects are added here, never by publishing: a release can only land on a project that
already exists, with the chip and board it was registered with.
"""
import argparse
import sys

from plonkmanifest import BOARD_RE, CHIP_RE, PROJECT_RE

from app import config, db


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
    add.add_argument("--private", action="store_true", help="hidden until accounts arrive (4c)")
    add.set_defaults(run=project_add)
    proj.add_parser("list").set_defaults(run=project_list)
    args = p.parse_args(argv)
    args.run(args, config.from_env())


if __name__ == "__main__":
    main()
