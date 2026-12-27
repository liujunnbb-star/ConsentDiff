"""Thin offline wrapper to invoke ConsentDiff from a standalone agent skill install.

Standard library only (Python 3.8+). Locates the installed `consentdiff` package,
an adjacent repository root, or a user-supplied `--repo` / `CONSENTDIFF_REPO` path.
"""
import os
import subprocess
import sys
from pathlib import Path


def _locate_repo(explicit_repo=None):
    candidates = []
    if explicit_repo:
        candidates.append(Path(explicit_repo))
    env_repo = os.environ.get("CONSENTDIFF_REPO")
    if env_repo:
        candidates.append(Path(env_repo))
    here = Path(__file__).resolve()
    if len(here.parents) >= 4:
        candidates.append(here.parents[3])
    candidates.append(Path.cwd())
    for cand in candidates:
        if (cand / "consentdiff" / "cli.py").is_file():
            return cand
    return None


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    explicit_repo = None
    if len(args) >= 2 and args[0] == "--repo":
        explicit_repo = args[1]
        args = args[2:]
    elif args and args[0].startswith("--repo="):
        explicit_repo = args[0].split("=", 1)[1]
        args = args[1:]

    env = dict(os.environ)
    repo = _locate_repo(explicit_repo)
    if repo is not None:
        existing = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = str(repo) + (os.pathsep + existing if existing else "")

    proc = subprocess.run([sys.executable, "-m", "consentdiff"] + args, env=env)
    return int(proc.returncode)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
