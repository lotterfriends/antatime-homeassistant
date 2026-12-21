"""Konstanten der AnTaTime-Integration."""

from logging import Logger, getLogger
from typing import Final

DOMAIN: Final = "antatime"
LOGGER: Logger = getLogger(__package__)

CONF_CODE: Final = "code"
CONF_SERVER_KEY: Final = "server_key"
