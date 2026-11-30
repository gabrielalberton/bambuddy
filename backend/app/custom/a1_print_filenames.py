"""Keep the A1's FTP path and MQTT job name short and URL-safe."""

import hashlib
import os
import re
import unicodedata

from backend.app.utils.filename import derive_remote_filename

# This A1 has started a job with a 55-byte filename. Use that as our budget
# for the filename we send to it, including the extension.
_MAX_REMOTE_BYTES = 55
_PRINT_SUFFIXES = (".gcode.3mf", ".3mf", ".gcode")
_SAFE_STEM = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*")
_UNSAFE_CHARACTERS = re.compile(r"[^A-Za-z0-9_.-]+")


def _enabled() -> bool:
    return os.environ.get("BAMBUDDY_CUSTOM_A1_PRINT_FILENAMES") == "1"


def normalize_filename(filename: str) -> str:
    """Keep the file type and give incompatible names a readable, stable suffix."""
    if not _enabled():
        return filename

    suffix = next((suffix for suffix in _PRINT_SUFFIXES if filename.lower().endswith(suffix)), "")
    if not suffix:
        return filename

    stem = filename[: -len(suffix)]
    # The upstream dispatcher replaces spaces with underscores and appends
    # .3mf to raw G-code filenames. Budget for the name as the A1 receives it.
    remote_suffix = ".gcode.3mf" if suffix == ".gcode" else ".3mf"
    stem_budget = _MAX_REMOTE_BYTES - len(remote_suffix)
    wire_stem = stem.replace(" ", "_")
    if len(wire_stem) <= stem_budget and _SAFE_STEM.fullmatch(wire_stem):
        return stem + suffix

    ascii_stem = unicodedata.normalize("NFKD", wire_stem).encode("ascii", "ignore").decode("ascii")
    readable = _UNSAFE_CHARACTERS.sub("-", ascii_stem).strip("._-")
    digest = hashlib.sha256(stem.encode("utf-8")).hexdigest()[:12]
    prefix = readable[: stem_budget - len(digest) - 1].rstrip("._-") or "print"
    return f"{prefix}-{digest}{suffix}"


def dispatch_filename(filename: str, archive_filename: str | None = None) -> str:
    """Use the archive's stable name for the printer, including on reprints."""
    if _enabled():
        filename = normalize_filename(archive_filename or filename)
    return derive_remote_filename(filename)


def dispatch_name_forms(filename: str) -> tuple[str, ...]:
    if not _enabled() or not filename:
        return ()
    remote = dispatch_filename(filename)
    # The MQTT project_file command echoes the subtask without these suffixes.
    subtask = remote.replace(".3mf", "").replace(".gcode", "")
    return remote, subtask, f"{subtask}.gcode.3mf"


def archive_filename_matches_echo(archive_filename: str, observed: str) -> bool:
    from backend.app.main import _dispatched_name_matches_echo, _subtask_name_from_filename

    names = (_subtask_name_from_filename(archive_filename), *dispatch_name_forms(archive_filename))
    return any(_dispatched_name_matches_echo(name, observed) for name in names)


def cleanup_filename(archive_filename: str, reported_subtask: str) -> str:
    """Prefer the shortened SD path when it agrees with the firmware's echo."""
    aliases = dispatch_name_forms(archive_filename)
    if any(reported_subtask.casefold() == alias.casefold() for alias in aliases):
        return aliases[0]
    return derive_remote_filename(archive_filename)
