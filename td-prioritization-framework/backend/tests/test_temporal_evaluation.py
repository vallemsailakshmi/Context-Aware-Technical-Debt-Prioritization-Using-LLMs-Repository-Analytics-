from pathlib import Path
import stat

from scripts.run_temporal_evaluation import _temporary_repository_dir


def test_temporary_repository_dir_removes_read_only_git_files():
    with _temporary_repository_dir() as root:
        temporary_root = Path(root)
        object_file = temporary_root / "source" / ".git" / "objects" / "sample"
        object_file.parent.mkdir(parents=True)
        object_file.write_text("git object", encoding="utf-8")
        object_file.chmod(stat.S_IREAD)

    assert not temporary_root.exists()
