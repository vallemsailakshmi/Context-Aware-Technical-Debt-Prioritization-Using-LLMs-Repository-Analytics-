"""Code artifact model."""

from __future__ import annotations

import os
from pydantic import BaseModel, Field


class CodeArtifact(BaseModel):
    """Represents a single source-code file (artifact) within a repository."""

    file_path: str = Field(..., description="Relative path within the repository")
    class_name: str | None = Field(None, description="Primary class name, if applicable")
    source_code: str | None = Field(
        None, description="Source code contents (loaded lazily)"
    )

    def get_source_code(self, repo_root: str) -> str:
        """Read and cache the source code from disk.

        Args:
            repo_root: Absolute path to the cloned repository root.

        Returns:
            The file's source code as a string.
        """
        if self.source_code is not None:
            return self.source_code

        full_path = os.path.join(repo_root, self.file_path)
        try:
            with open(full_path, "r", encoding="utf-8", errors="replace") as f:
                self.source_code = f.read()
        except (OSError, IOError):
            self.source_code = ""
        return self.source_code
