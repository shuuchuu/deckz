from pathlib import Path
from typing import Self

from pydantic import BaseModel, ConfigDict, EmailStr

from ..utils import load_user_file


class MailsConfig(BaseModel):
    """The user's `mails.yml`, which `deckz random` reads."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    api_key: str
    """A SendGrid API key allowed to send mail."""
    mail: str
    """The sender's address, one SendGrid accepts."""
    to: dict[str, EmailStr]
    """The participants: each one's address, by name."""

    @classmethod
    def from_yaml(cls, path: Path) -> Self:
        """Read the file.

        Returns:
            Its content.
        """
        return load_user_file(cls, path)
