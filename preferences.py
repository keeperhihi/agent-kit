#!/usr/bin/env python3
"""Install client preferences and resources, optionally using a gateway integration."""

import argparse
import copy
import filecmp
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile
import time

try:
    import tomlkit
except ImportError:
    sys.exit("Run install.sh (or install.ps1 on Windows) to prepare the Python environment.")


REPO = Path(__file__).resolve().parent
FILES = {
    "claude": ("settings.json", "plugins/claude-hud/config.json"),
    "codex": ("config.toml",),
    "agy": ("antigravity-cli/settings.json", "agy-powerline/statusline.config.json"),
}
STATE = ".agent-kit/preferences.json"
BACKUPS = Path(".agent-kit/backups")
KEEP_BACKUPS = 10
BACKUP_NAME = re.compile(r"\d{8}-\d{6}(\.\d+)?")
# agy's CLI, app and IDE all read ~/.gemini/AGENTS.md and ~/.gemini/config/skills.
INSTRUCTIONS = {"claude": "CLAUDE.md", "codex": "AGENTS.md", "agy": "AGENTS.md"}
SKILLS = {"claude": "skills", "codex": "skills", "agy": "config/skills"}
# Entries a client maintains in its own skills directory, besides hidden ones such as Codex's
# bundled .system: Claude Code keeps the skills synced from the account in skills/synced.
CLIENT_SKILLS = {"claude": {"synced"}, "codex": set(), "agy": set()}
# Firecrawl's skills drive its CLI, so they are linked only where the firecrawl command exists.
FIRECRAWL_SETUP = "npx -y firecrawl-cli@1.19.27 init -y --browser --skip-skills"
MISSING = object()
# What a path in a client directory becomes: ("text", content, mode or None), ("link", source),
# ("copy", source), ("backup", entry saved in a backup), or ABSENT.
ABSENT = ("absent",)


def plain(value):
    return value.unwrap() if hasattr(value, "unwrap") else copy.deepcopy(value)


def parse(text, kind):
    value = tomlkit.parse(text) if kind == "toml" else json.loads(text)
    if not isinstance(value, dict):
        raise ValueError("configuration must be an object")
    return value


def dump(value, kind):
    if kind == "toml":
        return tomlkit.dumps(value)
    return json.dumps(value, ensure_ascii=False, indent=2) + "\n"


def packed(value, kind):
    if value is MISSING:
        return {"exists": False}
    value = plain(value)
    # TOML values can include dates and times, which JSON cannot store.
    return {"exists": True, "value": dump({"value": value}, kind)}


def unpacked(record, kind):
    if not record["exists"]:
        return MISSING
    return plain(parse(record["value"], kind)["value"])


def leaves(value, prefix=()):
    for key, child in value.items():
        path = prefix + (key,)
        if isinstance(child, dict):
            yield from leaves(child, path)
        else:
            yield path, plain(child)


def get(document, path):
    node = document
    for key in path:
        if not isinstance(node, dict) or key not in node:
            return MISSING
        node = node[key]
    return node


def put(document, path, value, created):
    node = document
    for depth, key in enumerate(path[:-1], 1):
        if key not in node:
            node[key] = {}
            parent = list(path[:depth])
            if parent not in created:
                created.append(parent)
        if not isinstance(node[key], dict):
            raise ValueError("cannot merge an object into " + ".".join(path[:depth]))
        node = node[key]
    node[path[-1]] = value


def remove(document, path):
    parent = get(document, path[:-1]) if len(path) > 1 else document
    if isinstance(parent, dict):
        parent.pop(path[-1], None)


def prune(document, created):
    remaining = []
    for path in sorted(created, key=len, reverse=True):
        node = get(document, path)
        if isinstance(node, dict) and not node:
            remove(document, path)
        elif node is not MISSING:
            remaining.append(path)
    return remaining


def regular(path):
    # Replacing a symlink would silently detach someone else's configuration.
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("expected a regular file: " + str(path))
    regular_parents(path)


def regular_parents(path):
    for parent in path.parents:
        if parent.is_symlink():
            raise ValueError("configuration parent is a symlink: " + str(parent))
        if parent.exists() and not parent.is_dir():
            raise ValueError("configuration parent is not a directory: " + str(parent))


def read_document(path, kind):
    regular(path)
    if not path.exists():
        return tomlkit.document() if kind == "toml" else {}
    try:
        return parse(path.read_text(encoding="utf-8"), kind)
    except Exception as error:
        # Parser messages may echo credentials from the live file.
        raise ValueError("invalid " + kind.upper() + " in " + str(path)) from error


def atomic_write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".agent-kit.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as stream:
            stream.write(text)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def restore_field(document, entry, kind):
    # Leave edits made by the client or another tool after our last application.
    if packed(get(document, entry["path"]), kind) != entry["applied"]:
        return
    original = unpacked(entry["original"], kind)
    if original is MISSING:
        remove(document, entry["path"])
    else:
        put(document, entry["path"], original, [])


def plan_preferences(client, directory, overrides):
    """Merge the repository's preference fields into the client's files.

    The record keeps each field's value from before agent-kit first set it, so a field the
    repository stops setting goes back to that value unless something else has changed it since.
    """
    state_path = directory / STATE
    state = read_document(state_path, "json")
    if state and state.get("version") != 1:
        raise ValueError("unsupported preference record: " + str(state_path))
    records = state.get("files", {})
    if any(relative not in FILES[client] for relative in records):
        raise ValueError("unexpected file in preference record: " + str(state_path))

    changes = {}
    new_records = {}
    for relative in FILES[client]:
        target = directory / relative
        kind = "toml" if target.suffix == ".toml" else "json"
        source = REPO / client / relative
        extra = overrides.get(relative, {})
        old = records.get(relative)
        if not source.exists() and old is None and not extra:
            continue
        document = read_document(target, kind)
        before = dump(document, kind)
        old = copy.deepcopy(old) if old else {"existed": target.exists(), "created": [], "fields": []}
        entries = {tuple(entry["path"]): entry for entry in old["fields"]}
        desired = dict(leaves(read_document(source, kind))) if source.exists() else {}
        additions = dict(extra.get("set", {}))
        additions.update({tuple(path): MISSING for path in extra.get("remove", [])})
        for path, value in additions.items():
            # A gateway can own a whole provider table, replacing its base
            # patch's individual fields without recording overlapping owners.
            for existing in list(desired):
                if existing[:len(path)] == path or path[:len(existing)] == existing:
                    del desired[existing]
            desired[path] = value

        for path in list(entries):
            if path not in desired:
                restore_field(document, entries.pop(path), kind)
        old["created"] = prune(document, old["created"])

        for path, value in desired.items():
            if path not in entries:
                entries[path] = {"path": list(path), "original": packed(get(document, path), kind)}
            if value is MISSING:
                remove(document, path)
            else:
                put(document, path, value, old["created"])
            entries[path]["applied"] = packed(get(document, path), kind)

        after = dump(document, kind)
        if not entries and not old["existed"] and not document and (kind == "json" or not after.strip()):
            changes[relative] = ABSENT
        elif after != before or (entries and not target.exists()):
            changes[relative] = ("text", after, None)
        if entries:
            old["fields"] = list(entries.values())
            new_records[relative] = old

    changes[STATE] = ("text", dump({"version": 1, "files": new_records}, "json"), None) if new_records else ABSENT
    return changes


def repository_skills():
    skills = {}
    for folder in [REPO / "skills", REPO / "vendor/skills"]:
        if not folder.is_dir():
            continue
        for skill in sorted(folder.iterdir()):
            if skill.name.startswith(".") or not (skill / "SKILL.md").is_file():
                continue
            if skill.name in skills:
                raise ValueError("duplicate skill name: " + skill.name)
            skills[skill.name] = skill
    return skills


def plan_resources(client, directory, skills, copied):
    """Link, or copy, the instructions and the repository's skills. The skills directory keeps
    only these and what the client maintains itself."""
    instructions = REPO / "instructions.md"
    if not instructions.is_file():
        raise ValueError("missing instructions: " + str(instructions))
    kind = "copy" if copied else "link"
    changes = {INSTRUCTIONS[client]: (kind, instructions)}
    changes.update({SKILLS[client] + "/" + name: (kind, path) for name, path in skills.items()})
    folder = directory / SKILLS[client]
    if folder.is_dir() and not folder.is_symlink():
        for entry in sorted(folder.iterdir()):
            relative = SKILLS[client] + "/" + entry.name
            if not entry.name.startswith(".") and entry.name not in CLIENT_SKILLS[client] \
                    and relative not in changes:
                changes[relative] = ABSENT
    return changes


def same_tree(left, right):
    if left.is_symlink() or right.is_symlink():
        return left.is_symlink() and right.is_symlink() and os.readlink(left) == os.readlink(right)
    if left.is_dir() and right.is_dir():
        names = {path.name for path in left.iterdir()}
        return names == {path.name for path in right.iterdir()} and all(
            same_tree(left / name, right / name) for name in names)
    return left.is_file() and right.is_file() and filecmp.cmp(left, right, shallow=False)


def unchanged(path, change):
    kind = change[0]
    if kind == "absent":
        return not path.exists() and not path.is_symlink()
    if kind == "text":
        return (path.is_file() and not path.is_symlink() and path.read_bytes() == change[1].encode("utf-8")
                and (change[2] is None or stat.S_IMODE(path.stat().st_mode) == change[2]))
    if kind == "link":
        return path.is_symlink() and os.readlink(path) == str(change[1])
    if kind == "copy":
        return not path.is_symlink() and same_tree(path, change[1])
    return False


def backup_key(path):
    stamp, _, number = path.name.partition(".")
    return stamp, int(number or 1)


def list_backups(directory):
    """A client's backups, oldest first."""
    folder = directory / BACKUPS
    if not folder.is_dir():
        return []
    return sorted((path for path in folder.iterdir() if BACKUP_NAME.fullmatch(path.name)
                   and path.is_dir() and not path.is_symlink()), key=backup_key)


def next_backup_name(directories):
    """Name a run's backups after the local time. Within the same second, or after the clock
    went back, number on from the newest backup so that the newest always sorts last."""
    name = time.strftime("%Y%m%d-%H%M%S")
    newest = max((backups[-1] for backups in map(list_backups, directories) if backups),
                 key=backup_key, default=None)
    if newest is not None and name <= backup_key(newest)[0]:
        stamp, number = backup_key(newest)
        name = stamp + "." + str(number + 1)
    return name


def commit_backup(directory, relatives, name):
    """Save the current version of every path about to change, before any of them is written.

    Regular files are copied now; links and directories are moved in right before they are
    replaced. Paths that do not exist yet are listed in `absent`.
    """
    folder = directory / BACKUPS
    folder.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".pending.", dir=folder))
    try:
        absent = []
        for relative in relatives:
            path = directory / relative
            if not path.exists() and not path.is_symlink():
                absent.append(relative)
            elif path.is_file() and not path.is_symlink():
                (staging / relative).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, staging / relative)
        if absent:
            (staging / "absent").write_text("".join(relative + "\n" for relative in absent), encoding="utf-8")
        backup = folder / name
        staging.rename(backup)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return backup


def backup_contents(backup, skills):
    """The paths a backup holds and the ones it lists as absent. Each skill in the client's
    skills directory is one entry; elsewhere every file or link is."""
    entries = []

    def visit(folder, prefix):
        for path in sorted(folder.iterdir()):
            relative = prefix + path.name
            if relative == "absent":
                continue
            if prefix == skills + "/" or path.is_symlink() or not path.is_dir():
                entries.append(relative)
            else:
                visit(path, relative + "/")

    visit(backup, "")
    listed = backup / "absent"
    absent = listed.read_text(encoding="utf-8").splitlines() if listed.is_file() else []
    for relative in [*entries, *absent]:
        if Path(relative).is_absolute() or "\\" in relative or any(
                part in ["", ".", ".."] for part in relative.split("/")):
            raise ValueError("unexpected path in backup: " + str(backup))
    return entries, absent


def place_resource(target, source, copied):
    """Put a link to source, or a copy of it, where target is, setting aside what is there."""
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".agent-kit.", dir=target.parent) as temporary:
        staged = Path(temporary) / "new"
        if not copied:
            staged.symlink_to(source, target_is_directory=source.is_dir())
        elif source.is_dir():
            shutil.copytree(source, staged, symlinks=True)
        else:
            shutil.copy2(source, staged)
        if target.exists() or target.is_symlink():
            target.rename(Path(temporary) / "old")
        staged.rename(target)


def write(path, change):
    kind = change[0]
    if kind == "text":
        atomic_write(path, change[1])
        if change[2] is not None:
            path.chmod(change[2])
    elif kind in ["link", "copy"]:
        place_resource(path, change[1], kind == "copy")
    elif kind == "backup":
        path.parent.mkdir(parents=True, exist_ok=True)
        if change[1].is_dir() and not change[1].is_symlink() and path.exists():
            path.unlink()
        os.replace(change[1], path)
    elif path.exists():
        path.unlink()


def apply(plans, name):
    """Write what differs in each client directory after saving the versions it replaces."""
    pending = {}
    for directory, changes in plans.items():
        changed = {relative: change for relative, change in changes.items()
                   if not unchanged(directory / relative, change)}
        if changed:
            for relative in changed:
                regular_parents(directory / relative)
            regular_parents(directory / BACKUPS / name)
            pending[directory] = changed
    backups = {directory: commit_backup(directory, changed, name) for directory, changed in pending.items()}
    for directory, changed in pending.items():
        # Records are written after the files they describe.
        for relative in sorted(changed, key=lambda relative: relative.startswith(".agent-kit/")):
            path = directory / relative
            if path.is_symlink() or path.is_dir():
                (backups[directory] / relative).parent.mkdir(parents=True, exist_ok=True)
                path.rename(backups[directory] / relative)
            write(path, changed[relative])
    return {directory: (backups[directory], sorted(changed)) for directory, changed in pending.items()}


def restore(clients, directories, name):
    """Swap the newest install's backups back into the clients it changed. What they replace
    becomes the newest backup, so restoring again redoes the install."""
    backups = {client: list_backups(directories[client]) for client in clients}
    newest = max((items[-1] for items in backups.values() if items), key=backup_key, default=None)
    if newest is None:
        raise ValueError("no backup to restore")
    restoring = {client: items[-1] for client, items in backups.items()
                 if items[-1:] and items[-1].name == newest.name}
    plans = {}
    for client, backup in restoring.items():
        entries, absent = backup_contents(backup, SKILLS[client])
        plan = plans[directories[client]] = {relative: ABSENT for relative in absent}
        plan.update({relative: ("backup", backup / relative) for relative in entries})
    done = apply(plans, name)
    for client, backup in restoring.items():
        directory = directories[client]
        shutil.rmtree(backup)
        print("Restored " + str(directory) + " from backup " + backup.name)
        if directory in done:
            saved, changed = done[directory]
            for relative in changed:
                print("  " + relative)
            print("  Replaced versions: " + str(saved))
    print("Restore again to switch back.")


def load_adapter(name):
    path = REPO / "gateways" / name / "adapter.py"
    if not path.is_file():
        return None
    spec = importlib.util.spec_from_file_location("agent_kit_gateway_" + name, path)
    adapter = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(adapter)
    return adapter


def main():
    os.umask(0o077)
    gateways = sorted(path.parent.name for path in (REPO / "gateways").glob("*/gateway.json"))
    selection = argparse.ArgumentParser(add_help=False)
    selection.add_argument("--gateway", "-gateway", choices=gateways,
                           help="also apply this gateway's settings")
    selected, _ = selection.parse_known_args()
    parser = argparse.ArgumentParser(description=__doc__, parents=[selection])
    parser.add_argument("clients", nargs="*", metavar="{claude,codex,agy}")
    parser.add_argument("-r", "--restore", action="store_true",
                        help="undo the latest install; restore again to redo it")
    parser.add_argument("--copy", action="store_true",
                        help="copy instructions and skills instead of linking them, so the repository can be removed")
    adapter = load_adapter(selected.gateway) if selected.gateway else None
    if adapter is not None:
        adapter.add_arguments(parser)
    args, unknown = parser.parse_known_args()
    if unknown:
        # Unknown gateway options may carry credentials; do not echo values.
        parser.error("unrecognized arguments; see --help for this gateway")
    if any(client not in FILES for client in args.clients):
        parser.error("clients must be claude, codex or agy")
    clients = list(dict.fromkeys(args.clients or FILES))
    directories = {
        "claude": Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude").resolve(),
        "codex": Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").resolve(),
        # agy has no variable that moves its directory.
        "agy": (Path.home() / ".gemini").resolve(),
    }
    name = next_backup_name(directories.values())
    if args.restore:
        restore(clients, directories, name)
        return

    # Plan every configuration, resource and credential change before writing.
    plans = {client: {} for client in clients}
    # A gateway records what it wrote outside the preference fields, such as a replaced login.
    # Installing without that gateway puts those back.
    for client in clients:
        for state in sorted((directories[client] / ".agent-kit/gateways").glob("*.json")):
            regular(state)
            if state.stem != args.gateway:
                owner = load_adapter(state.stem)
                if owner is None:
                    raise ValueError("no gateway adapter for " + str(state))
                plans[client].update(owner.release(directories[client], read_document))
    overrides, files = ({}, {}) if adapter is None else adapter.prepare(args, clients, directories, read_document)
    for client, changes in files.items():
        plans[client].update(changes)
    skills = repository_skills()
    skipped = [] if shutil.which("firecrawl") else [
        skill for skill in skills if skill == "firecrawl" or skill.startswith("firecrawl-")]
    for skill in skipped:
        del skills[skill]
    for client in clients:
        plans[client].update(plan_preferences(client, directories[client], overrides.get(client, {})))
        plans[client].update(plan_resources(client, directories[client], skills, args.copy))

    done = apply({directories[client]: plans[client] for client in clients}, name)
    for client in clients:
        directory = directories[client]
        if directory not in done:
            print(str(directory) + " is up to date")
            continue
        saved, changed = done[directory]
        for old in list_backups(directory)[:-KEEP_BACKUPS]:
            shutil.rmtree(old)
        print("Updated " + str(directory))
        for relative in changed:
            print("  " + relative)
        print("  Previous versions: " + str(saved))
    if done:
        print("Undo this install with -r (-Restore for install.ps1).")
    if args.gateway:
        gateway_dir = REPO / "gateways" / args.gateway
        print("Gateway integration: " + read_document(gateway_dir / "gateway.json", "json")["name"])
        print("  Setup: " + str(gateway_dir / "README.md"))
    if skipped:
        print("Skipped " + ", ".join(skipped) + ": the firecrawl command was not found.")
        print("To add them, install the Firecrawl CLI and log in (needs Node.js), then run the installer again:")
        print("  " + FIRECRAWL_SETUP)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError) as error:
        sys.exit("Error: " + str(error))
