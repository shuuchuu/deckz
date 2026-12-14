from logging import getLogger
from pathlib import Path
from typing import Any, Self

from niquests import post
from pydantic import BaseModel, ConfigDict

from ..utils import load_user_file


class IssuesConfig(BaseModel):
    """The user's `github-issues.yml`, which `deckz issue` reads."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    api_key: str
    """A GitHub token allowed to create issues in the repository."""
    repo: str
    """The repository's name."""
    owner: str
    """The user or organization owning it."""
    project: int | None = None
    """The number of a project of `owner` to add each issue to."""

    @classmethod
    def from_yaml(cls, path: Path) -> Self:
        """Read the file.

        Returns:
            Its content.
        """
        return load_user_file(cls, path)


class GitHubAPI:
    def __init__(self, api_key: str) -> None:
        self._api_key = api_key
        self._logger = getLogger(__name__)

    def _run_query(self, query: str) -> dict[str, Any]:
        response = post(
            "https://api.github.com/graphql",
            json={"query": query},
            headers={"Authorization": f"token {self._api_key}"},
        )
        response.raise_for_status()
        return response.json()

    def create_issue(
        self,
        owner: str,
        repo: str,
        title: str,
        body: str | None,
        project_number: int | None,
    ) -> str:
        self._logger.info("Retrieving repository id")
        repo_id = self.get_repo_id(owner=owner, repo=repo)
        extras = ""
        if body is not None:
            extras += f'body: "{body}"\n'
        if project_number is not None:
            self._logger.info("Retrieving project id")
            project_id = self.get_project_id(owner=owner, project_number=project_number)
            extras += f'projectIds: ["{project_id}"]\n'
        self._logger.info("Creating issue")
        response = self._run_query(
            f"""
            mutation {{
              createIssue(input: {{
                repositoryId: "{repo_id}"
                title: "{title}"
                {extras}
              }})
              {{
                issue {{
                  url
                }}
              }}
            }}
            """
        )
        return response["data"]["createIssue"]["issue"]["url"]

    def get_repo_id(self, owner: str, repo: str) -> str:
        response = self._run_query(
            f"""
            {{
              repository(name: "{repo}", owner: "{owner}") {{
                id
              }}
            }}
            """
        )
        return response["data"]["repository"]["id"]

    def get_project_id(self, owner: str, project_number: int) -> str:
        response = self._run_query(
            f"""
            {{
              repositoryOwner(login: "{owner}") {{
                ... on User {{
                  project(number: {project_number}) {{
                    id
                  }}
                }}
                ... on Organization {{
                  project(number: {project_number}) {{
                    id
                  }}
                }}
              }}
            }}
            """
        )
        return response["data"]["repositoryOwner"]["project"]["id"]
