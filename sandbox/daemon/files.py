import errno
import os
import stat
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from shutil import rmtree
from uuid import UUID, uuid4

WORKSPACE = Path("/workspace")
MAX_FILE_BYTES = 1_048_576
DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


class WorkspaceError(ValueError):
    """The requested path or file is unsupported by the workspace API."""


def workspace_path(path: str) -> Path:
    candidate = WORKSPACE / PurePosixPath(path)
    if "\0" in path or ".." in candidate.parts or not candidate.is_relative_to(WORKSPACE):
        raise WorkspaceError("Use a path inside /workspace without '..'.")
    return candidate


@contextmanager
def open_parent(path: Path, *, create: bool = False):
    parts = path.relative_to(WORKSPACE).parts
    if not parts:
        raise WorkspaceError("Provide a file path inside /workspace.")

    # Open each directory relative to the previous descriptor, without following links.
    directory = os.open(WORKSPACE, DIRECTORY_FLAGS)
    try:
        for part in parts[:-1]:
            if create:
                try:
                    os.mkdir(part, dir_fd=directory)
                except FileExistsError:
                    pass
            child = os.open(part, DIRECTORY_FLAGS, dir_fd=directory)
            os.close(directory)
            directory = child
        yield directory, parts[-1]
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENOTDIR):
            raise WorkspaceError("File paths must use real workspace directories and files.") from exc
        raise
    finally:
        os.close(directory)


def read_file(path: Path) -> str:
    with open_parent(path) as (directory, name):
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        with os.fdopen(os.open(name, flags, dir_fd=directory), "rb") as file:
            if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
                raise WorkspaceError("Only regular files can be read.")
            content = file.read(MAX_FILE_BYTES + 1)

    if len(content) > MAX_FILE_BYTES:
        raise WorkspaceError("The text file exceeds 1 MiB.")
    try:
        return content.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise WorkspaceError("The file must contain UTF-8 text.") from exc


def write_file(path: Path, content: str) -> int:
    try:
        data = content.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise WorkspaceError("The content must be valid UTF-8 text.") from exc
    if len(data) > MAX_FILE_BYTES:
        raise WorkspaceError("The text file exceeds 1 MiB.")

    with open_parent(path, create=True) as (directory, name):
        temp_name = f".biyoo-{uuid4().hex}.tmp"
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        descriptor = os.open(temp_name, flags, mode=0o644, dir_fd=directory)
        try:
            with os.fdopen(descriptor, "wb") as file:
                file.write(data)
            # The rename publishes the complete file in one operation.
            os.replace(temp_name, name, src_dir_fd=directory, dst_dir_fd=directory)
        except BaseException:
            os.unlink(temp_name, dir_fd=directory)
            raise
    return len(data)


def remove_entry(directory: int, name: str) -> None:
    try:
        if stat.S_ISDIR(os.stat(name, dir_fd=directory, follow_symlinks=False).st_mode):
            rmtree(name, dir_fd=directory)
        else:
            os.unlink(name, dir_fd=directory)
    except FileNotFoundError:
        pass


def purge_workspace(reset: bool, bot_ids: list[UUID], handoff_ids: list[UUID]) -> None:
    root = os.open(WORKSPACE, DIRECTORY_FLAGS)
    try:
        if reset:
            for name in os.listdir(root):
                if name != "skills":
                    remove_entry(root, name)
            for folder in ("bots", "shared", "artifacts"):
                os.mkdir(folder, dir_fd=root)
            return
        for folder, ids in (("bots", bot_ids), ("artifacts", bot_ids), ("shared", handoff_ids)):
            try:
                directory = os.open(folder, DIRECTORY_FLAGS, dir_fd=root)
            except FileNotFoundError:
                continue
            try:
                for identifier in ids:
                    remove_entry(directory, str(identifier))
            finally:
                os.close(directory)
    finally:
        os.close(root)
