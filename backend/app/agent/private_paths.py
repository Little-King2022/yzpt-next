"""Reserved provider-protocol files are never part of the public file interface."""

from pathlib import Path

PROVIDER_CONTEXT_NAME = "provider-context.fernet"
LEGACY_PROVIDER_CONTEXT_NAME = "provider-context.dpapi"


def is_private_agent_path(path: Path) -> bool:
    """Cover reserved files, atomic-write temporaries and resolved symlink targets."""
    for candidate in (path, path.resolve()):
        for component in candidate.parts:
            name = component.casefold()
            if name == "provider-context" or name.startswith("provider-context."):
                return True
    return False


def is_private_artifact_record(root: Path, record: dict) -> bool:
    data = record.get("data", record)
    references = (
        data.get("path_rel"),
        data.get("external_path"),
        record.get("name"),
        data.get("name"),
    )
    return any(is_private_agent_path(root / reference) for reference in references if reference)
