"""Repository model."""

from pydantic import BaseModel, Field


class Repository(BaseModel):
    """Represents a Git repository to be analyzed."""

    repo_url: str = Field(..., description="URL of the Git repository")
    name: str = Field("", description="Human-readable repository name")
    language: str = Field("python", description="Primary programming language")

    def model_post_init(self, __context) -> None:
        """Derive name from URL if not provided."""
        if not self.name:
            # Extract repo name from URL (e.g. "requests" from ".../requests.git")
            url = self.repo_url.rstrip("/")
            if url.endswith(".git"):
                url = url[:-4]
            self.name = url.rsplit("/", 1)[-1]
