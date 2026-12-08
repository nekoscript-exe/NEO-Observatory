"""Configura el secreto local desde un TXT o mediante entrada sin eco."""

import argparse
from getpass import GetPassWarning, getpass
import json
import os
from pathlib import Path
import re
import tempfile
import warnings

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archivo", type=Path)
    args = parser.parse_args()
    try:
        with warnings.catch_warnings():
            warnings.filterwarnings("error", category=GetPassWarning)
            raw = (
                args.archivo.read_text(encoding="utf-8-sig")
                if args.archivo
                else getpass("Llave NASA: ")
            )
        token = raw.strip()
        if args.archivo:
            candidates = re.findall(r"(?<![A-Za-z0-9])[A-Za-z0-9]{40}(?![A-Za-z0-9])", raw)
            if len(candidates) == 1:
                token = candidates[0]
        if re.fullmatch(r"[A-Za-z0-9]{40}", token) is None:
            parser.exit(1, "El contenido debe ser únicamente una llave NASA válida.\n")
        target = ROOT / ".streamlit" / "secrets.toml"
        target.parent.mkdir(exist_ok=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(
                dir=target.parent, mode="w", encoding="utf-8", suffix=".tmp", delete=False
            ) as handle:
                temporary = Path(handle.name)
                os.fchmod(handle.fileno(), 0o600)
                handle.write(f"mi_token = {json.dumps(token)}\n")
            os.replace(temporary, target)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
    except (OSError, UnicodeError, EOFError, GetPassWarning):
        parser.exit(1, "No se pudo leer la llave o guardar el secreto local.\n")
    print("Se configuró .streamlit/secrets.toml con permisos privados.")


if __name__ == "__main__":
    main()
