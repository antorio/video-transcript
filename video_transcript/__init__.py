"""Transcripts of many videos at once, made with Whisper on this computer."""

SAMPLE_RATE = 16000


class Problem(Exception):
    """Something is wrong with one video. The message is shown to the user, and the queue goes on with the next."""


class Halt(Exception):
    """Something is wrong that the next video would run into as well, so the queue stops until the user goes on."""
