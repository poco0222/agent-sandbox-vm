"""Shared VM deployment entry points."""

DEFAULT_TIMEZONE = 'America/Los_Angeles'


class SetupError(ValueError):
    """A user-facing error whose message contains no private inputs."""


class ActionRequired(SetupError):
    """A deployment needs a user decision or an input change."""
