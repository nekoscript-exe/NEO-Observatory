"""Busca la llave local en archivos publicables, stage e historial alcanzable."""

import os
from pathlib import Path
import subprocess
import tomllib


ROOT = Path(__file__).resolve().parents[1]
SECRET_PATH = ".streamlit/secrets.toml"


def git(*args):
    return subprocess.run(
        ["git", *args], cwd=ROOT, check=True, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    ).stdout


def main():
    try:
        token = tomllib.loads((ROOT / SECRET_PATH).read_text(encoding="utf-8"))["mi_token"]
        if not isinstance(token, str) or not token.strip():
            print("Falta una llave local para la auditoría.")
            return 1
        needle = token.strip().encode()
        git("rev-parse", "--git-dir")
        paths = git("ls-files", "-z", "--cached", "--others", "--exclude-standard")
        for name in set(paths.split(b"\0")) - {b""}:
            path = ROOT / os.fsdecode(name)
            if name == SECRET_PATH.encode() or needle in name or (
                path.is_file() and not path.is_symlink() and needle in path.read_bytes()
            ):
                print("Se detectó material sensible entre los archivos publicables.")
                return 1

        staged = git("ls-files", "-s", "-z")
        for entry in staged.split(b"\0"):
            if entry:
                metadata, name = entry.split(b"\t", 1)
                mode, oid, _ = metadata.split()
                if name == SECRET_PATH.encode() or needle in name or (
                    mode != b"160000" and needle in git("cat-file", "blob", oid.decode())
                ):
                    print("Se detectó material sensible en el índice de Git.")
                    return 1

        history = git("rev-list", "--objects", "--all")
        for line in history.splitlines():
            oid = line.split(maxsplit=1)[0].decode()
            if SECRET_PATH.encode() in line or needle in line or needle in git("cat-file", "-p", oid):
                print("Se detectó material sensible en un objeto del historial de Git.")
                return 1
        git("check-ignore", "--quiet", "--", SECRET_PATH)
    except (OSError, KeyError, tomllib.TOMLDecodeError, subprocess.CalledProcessError):
        print("No se pudo completar la auditoría. Revisa el secreto local y el repositorio Git.")
        return 1

    print("La llave local no figura en los archivos publicables, el índice ni el historial alcanzable.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
