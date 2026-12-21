import getpass, subprocess, sys, os
from pathlib import Path

os.environ["WSL_UTF8"] = "1"


def start(opts, key):
    path = Path(__file__).resolve().with_name("run.py")
    location = "/mnt/" + path.drive[0].lower() + path.as_posix()[2:]
    return subprocess.run(
        ["wsl", "-d", "mini-refactor-fresh", "--exec", "python3", location, *opts],
        input=key + "\n",
        text=True,
    ).returncode


if __name__ == "__main__":
    sys.exit(start(sys.argv[1:], getpass.getpass("KEY> ")))
