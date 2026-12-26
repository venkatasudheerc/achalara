#!/usr/bin/env python3
"""What others are changing now. Run: python3 smriti/in_flight.py

Lists pushed branches not yet in main, and marks the files they share with yours (committed or
not). Uses git alone, so it cannot see work nobody has pushed. Changes nothing but the fetch.
"""
import subprocess
import sys

# Two branches adding a file here conflict even when no file is the same.
SHARED_FOLDERS = ("backend/migrations/versions/", "backend/migrations_md/versions/")


def git(*args):
    done = subprocess.run(["git", *args], capture_output=True, text=True)
    if done.returncode:
        sys.exit(f"git {' '.join(args)}: {done.stderr.strip()}")
    return [line for line in done.stdout.split("\n") if line]


def remote():
    """The GitHub remote: `mine` on Sai's computer, `origin` in a fresh clone."""
    names = git("remote")
    for name in ("mine", "origin"):
        if name in names:
            return name
    sys.exit("No remote called mine or origin.")


def shared(ours, theirs):
    both = sorted(ours & theirs)
    for folder in SHARED_FOLDERS:
        if all(any(f.startswith(folder) for f in side) for side in (ours, theirs)):
            both.append(f"{folder} (both add migrations: the second to merge must re-point its own)")
    return both


def main():
    name = remote()
    git("fetch", "--quiet", "--prune", name)
    main_branch = f"{name}/main"
    here = (git("branch", "--show-current") or [""])[0]
    ours = set(git("diff", "--name-only", f"{main_branch}...HEAD"))
    ours |= set(git("diff", "--name-only", "HEAD"))
    ours |= set(git("ls-files", "--others", "--exclude-standard", "--full-name", ":/"))

    branches = git(
        "for-each-ref", "--no-merged", main_branch, "--sort=-committerdate",
        "--format=%(refname)|%(committerdate:short)|%(authorname)|%(subject)", f"refs/remotes/{name}",
    )
    count = 0
    for line in branches:
        ref, day, author, subject = line.split("|", 3)
        branch = ref.removeprefix(f"refs/remotes/{name}/")
        if branch in ("HEAD", here):
            continue
        count += 1
        theirs = set(git("diff", "--name-only", f"{main_branch}...{ref}"))
        print(f"{branch}  ({day}, {author}, {len(theirs)} files)\n    {subject}")
        for item in shared(ours, theirs):
            print(f"    ALSO YOURS: {item}")
    print(f"{count} other branch(es) not in {main_branch}. Unpushed work does not show here.")


if __name__ == "__main__":
    main()
