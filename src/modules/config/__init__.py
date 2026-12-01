"""Settings model plus its on-disk persistence (preferences + named profiles)."""
from . import paths, preferences, profiles
from .settings import Settings

__all__ = ["Settings", "paths", "preferences", "profiles"]
