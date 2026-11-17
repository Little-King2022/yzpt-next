"""Versioned sample-to-raster regression with independent grouped validation."""

def run(root, params, progress):
    from .runner import run as execute

    return execute(root, params, progress)

__all__ = ["run"]
