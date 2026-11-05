"""Lazy imports for the optional ``[game]`` extra, so the base install stays light."""

from __future__ import annotations

from flowmusic_cli.errors import UsageError

INSTALL_HINT = (
    'Install the extra: uv tool install --force "flowmusic-cli[game]"  '
    '(or: pipx install "flowmusic-cli[game]", pip install "flowmusic-cli[game]")'
)


def require_game_deps():
    """Return ``(numpy, soundfile)`` or raise a UsageError with install advice."""
    try:
        import numpy
        import soundfile
    except (ImportError, OSError) as e:  # soundfile raises OSError if libsndfile is missing
        raise UsageError(f"Looping needs the optional [game] extra (numpy + soundfile): {e}",
                         hint=INSTALL_HINT) from e
    return numpy, soundfile
