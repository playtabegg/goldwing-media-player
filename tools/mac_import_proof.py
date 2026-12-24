"""Import the Mac's own modules with the files inside a finished ``Goldwing.app``.

    python tools/mac_import_proof.py dist/mac-arm64/Goldwing.app MediaPlayer

Goldwing plays without these modules when macOS refuses one, and says nothing,
so a module that cannot load would only show as a play key that does nothing.
``build_mac.py`` runs this in a Python of its own, for the processor the app is
for. Python's own library is the one running. Everything else must come out of
the app: this desk's copies are taken out of reach first.
"""

from __future__ import annotations

import importlib
import importlib.machinery
import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PyInstaller.archive.readers import ZlibArchiveReader

#: How PyInstaller marks a package, and one with no file of its own.
_PACKAGE = (1, 3)


class FromTheApp:
    """Finds a module in the app, and nowhere else."""

    def __init__(self, app: Path) -> None:
        self.files = app / "Contents" / "Frameworks"
        self.archive = python_modules(app)

    def find_spec(self, name: str, _path: object = None, _target: object = None) -> importlib.machinery.ModuleSpec | None:
        if name.split(".")[0] in sys.stdlib_module_names:
            return None
        if name in self.archive.toc:
            place = self.files.joinpath(*name.split("."))
            package = self.archive.toc[name][0] in _PACKAGE
            spec = importlib.machinery.ModuleSpec(name, self, origin=str(place), is_package=package)
            if package:
                spec.submodule_search_locations = [str(place)]
            return spec
        for ending in importlib.machinery.EXTENSION_SUFFIXES:
            place = self.files.joinpath(*name.split(".")).with_suffix(ending)
            if place.is_file():
                return importlib.util.spec_from_file_location(name, place)
        raise ModuleNotFoundError(f"{name} is not in the app", name=name)

    def create_module(self, _spec: importlib.machinery.ModuleSpec) -> None:
        return None

    def exec_module(self, module: ModuleType) -> None:
        code = self.archive.extract(module.__name__)
        if code is not None:
            exec(code, module.__dict__)


def python_modules(app: Path) -> ZlibArchiveReader:
    """The archive inside the program that holds its Python modules."""
    # Here, because only a Python that builds has PyInstaller.
    from PyInstaller.archive.readers import CArchiveReader

    program = CArchiveReader(str(app / "Contents" / "MacOS" / app.stem))
    return program.open_embedded_archive(next(name for name in program.toc if name.startswith("PYZ")))


def main(app: Path, names: list[str]) -> int:
    finder = FromTheApp(app)
    sys.path[:] = [place for place in sys.path if "site-packages" not in place]
    sys.meta_path.insert(0, finder)  # type: ignore[arg-type]
    for name in names:
        try:
            importlib.import_module(name)
        except ImportError as problem:
            print(f"{name} will not load from {app.name}: {problem}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]), sys.argv[2:]))
