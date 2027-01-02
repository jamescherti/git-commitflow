#!/usr/bin/env python3
#
# Copyright (c) 2020-2026 James Cherti
# URL: https://github.com/jamescherti/git-commitflow
#
# This program is free software: you can redistribute it and/or modify it under
# the terms of the GNU General Public License as published by the Free Software
# Foundation, either version 3 of the License, or (at your option) any later
# version.
#
# This program is distributed in the hope that it will be useful, but WITHOUT
# ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS
# FOR A PARTICULAR PURPOSE. See the GNU General Public License for more
# details.
#
# You should have received a copy of the GNU General Public License along with
# this program. If not, see <https://www.gnu.org/licenses/>.
#
"""Git commitflow command-line interface."""

import argparse
import contextlib
import logging
import os
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

if sys.platform != "win32":
    import pwd

from prompt_toolkit import prompt as pt_prompt

try:
    from colorama import Fore, Style
except ImportError:

    class Fore:  # type: ignore[no-redef]
        """Fallback ANSI foreground colors when colorama is unavailable."""

        WHITE: str = ""
        GREEN: str = ""
        RED: str = ""
        YELLOW: str = ""
        LIGHTYELLOW_EX: str = ""
        RESET: str = ""

    class Style:  # type: ignore[no-redef]
        """Fallback ANSI style attributes when colorama is unavailable."""

        RESET_ALL: str = ""


from .cache_file import CacheFile
from .helpers import remove_matching_filenames, replace_home_with_tilde
from .prompt_manager import PromptManager

logger = logging.getLogger(__name__)

# TODO: Add configuration file for the following options:
# GIT_DIFF_OPTS = ['--', ':!*.asc', ':!*vault.yaml', ':!*vault.yml']
# MIN_COMMIT_MESSAGE_SIZE = 6
# IGNORE_FILENAMES_REGEX = ["^flycheck_", "^flymake_"]

GIT_DIFF_OPTS: list[str] = []
MIN_COMMIT_MESSAGE_SIZE: int = 1
SHORT_COMMIT_MESSAGE_SIZE: int = 6
PROMPT_IDLE_TIMEOUT: int = 180
GIT_COMMITFLOW_DATA_DIR: Path = Path("~/.config/git-commitflow").expanduser()
CACHE_FILE: Path = GIT_COMMITFLOW_DATA_DIR / "repo-data.json"
IGNORE_FILENAMES_REGEX: list[str] = []
HISTORY_LENGTH: int = 256


class GitCommitFlow:
    """Main controller for the Git commit workflow."""

    def __init__(self) -> None:
        """Initialize the GitCommitFlow controller."""
        self.args: argparse.Namespace = self._parse_args()
        GIT_COMMITFLOW_DATA_DIR.mkdir(parents=True, exist_ok=True)

        self.git_repo_dir: Path = self._find_git_repo_dir()
        self.branch: str = self._get_first_line_cmd("git symbolic-ref --short HEAD")
        self.amount_commits: int = self._count_commits()
        self.prompt_manager: PromptManager = self._init_prompt_and_history()
        self.cache: CacheFile = CacheFile(CACHE_FILE)

    def _init_prompt_and_history(self) -> PromptManager:
        """
        Initialize history and prompt manager.

        :return: Configured PromptManager instance.
        :rtype: PromptManager
        """
        # History
        prompt_history_file: Path | None = None
        dot_git_dir: str = self._get_first_line_cmd(
            "git rev-parse --git-common-dir"
        ).strip()
        if not dot_git_dir:
            print("Error: The .git directory could not be located", file=sys.stderr)
            sys.exit(1)

        prompt_history_file = (
            Path(dot_git_dir).resolve().joinpath("git-commitflow-history.rl")
        )

        logger.debug("[DEBUG] History file: %s", str(prompt_history_file))

        return PromptManager(
            history_file=prompt_history_file, history_length=HISTORY_LENGTH
        )

    def _parse_args(self) -> argparse.Namespace:
        """
        Parse command-line arguments.

        :return: Parsed arguments namespace.
        :rtype: argparse.Namespace
        """
        usage: str = "%(prog)s [--option] [args]"
        parser: argparse.ArgumentParser = argparse.ArgumentParser(
            description=__doc__.splitlines()[0], usage=usage
        )
        parser.add_argument(
            "-p",
            "--push",
            default=False,
            action="store_true",
            required=False,
            help=(
                "Git push after a successful commit. (The references are "
                "pushed only if they have not been pushed previously. The "
                "git-commitflow tool keeps track of the references that "
                "have been pushed, preventing the same reference from being "
                "pushed multiple times. This minimizes redundant pushes.)"
            ),
        )

        parser.add_argument(
            "files",
            nargs="*",
            default=[],
            help="Files to commit. If none are specified, commits all files.",
        )

        # parser.add_argument(
        #     "-r",
        #     "--recursive",
        #     default=False,
        #     action="store_true",
        #     required=False,
        #     help="Apply git-commitflow to all submodules",
        # )

        return parser.parse_args()

    def main(self) -> None:
        """Execute the main workflow."""
        errno: int = 0

        if (
            self.amount_commits > 0
            and len(
                self._run("git --no-pager diff --name-only --diff-filter=TXBU HEAD")
            )
            > 0
        ):
            print(f"There is an issue in the repository '{self.git_repo_dir}'.")
            sys.exit(1)

        # Buggy
        # self.git_submodule_foreach()

        status_cmd: list[str] = ["git", "status", "--porcelain"]
        if self.args.files:
            status_cmd.extend(["--"])
            status_cmd.extend(self.args.files)

        if self._run(status_cmd):
            if not self.args.files:
                self.git_add()
            else:
                self._run(["git", "add", "--", *self.args.files])

            # Commit
            errno = self.git_ci()
        else:
            print(f"[COMMIT] Nothing to commit (Path: '{self.git_repo_dir}').")

        if errno == 0 and self.args.push:
            try:
                self.cache.load()
                if not self.git_push():
                    errno = 1
            finally:
                self.cache.save()

        sys.exit(errno)

    # def git_submodule_foreach(self) -> None:
    #     try:
    #         git_commit_wrapper_recursive: int = \
    #             int(os.environ.get("GIT_COMMIT_WRAPPER_RECURSIVE", "0"))
    #     except ValueError:
    #         git_commit_wrapper_recursive = 0
    #
    #     if self.args.recursive or git_commit_wrapper_recursive:
    #         if not (self.git_repo_dir / ".gitmodules").is_file():
    #             return
    #
    #         git_ci_script: Path = Path(__file__).absolute()
    #         print(f"{Fore.LIGHTYELLOW_EX}[SUBMODULE FORREACH] "
    #               f"{self.git_repo_dir}{Fore.RESET}")
    #         cmd: list[str] = ["git", "submodule", "--quiet", "foreach",
    #         "--recursive",
    #                           str(git_ci_script)]
    #         if self.args.push:
    #             cmd += ["--push"]
    #         try:
    #             subprocess.check_call(cmd)
    #         except subprocess.CalledProcessError as proc_err:
    #             print(f"Error: {proc_err}", file=sys.stderr)
    #             sys.exit(1)

    def git_ci(self) -> int:
        """
        Perform the git commit.

        :return: Exit status code.
        :rtype: int
        """
        print(f"{Fore.LIGHTYELLOW_EX}[GIT COMMIT] {self.git_repo_dir}{Fore.RESET}")
        git_commit_opts: list[str] = []

        if not self.args.files:
            git_commit_opts.append("-a")

        use_git_commit: bool = False
        try:
            commit_message: str = self.diff_and_get_commit_message()
        except (KeyboardInterrupt, EOFError):
            print()
            sys.exit(1)

        if commit_message == "/skip":
            sys.exit(0)

        if commit_message == "/edit":
            use_git_commit = True

        if use_git_commit:
            cmd: list[str] = ["git", "commit"]
            if not self.args.files:
                cmd.append("-a")
            else:
                cmd.extend(["--"])
                cmd.extend(self.args.files)
            print("[RUN] ", subprocess.list2cmdline(cmd))
            return subprocess.call(cmd)
        if commit_message:
            git_commit_opts.extend(["-m", commit_message])
            print(f"Commit message: {commit_message}")
        else:
            git_commit_opts.extend(["--reset-author"])
            if self.amount_commits > 0:
                # Reuse the commit message of the previous commit
                git_commit_opts.extend(["--reuse-message=HEAD"])

        if self.args.files:
            git_commit_opts.extend(["--"])
            git_commit_opts.extend(self.args.files)

        print("[RUN] git commit", " ".join(git_commit_opts))
        try:
            subprocess.check_call(["git", "commit", *git_commit_opts])

            print()
            print(Fore.GREEN + "[COMMIT] git commit was SUCCESSFUL." + Fore.RESET)
        except subprocess.CalledProcessError:
            print()
            print(Fore.RED + "[COMMIT] git commit has FAILED." + Fore.RESET)
            return 1

        return 0

    def git_push(self) -> bool:
        """
        Perform git push sequence.

        :return: Success boolean flag.
        :rtype: bool
        """
        if self.amount_commits == 0 or not self._run(["git", "remote", "-v"]):
            return True

        remote_url: str = self._get_first_line_cmd("git ls-remote --get-url")
        if not remote_url:
            return False

        git_push_commit_refs: dict[str, Any] = self.cache.get(
            "git_push_commit_refs", {}
        )

        git_push_commit_refs.setdefault(remote_url, {})
        git_push_commit_refs[remote_url].setdefault(self.branch, "")

        commit_ref: str = self._get_first_line_cmd("git rev-parse --verify HEAD")

        if commit_ref == git_push_commit_refs[remote_url][self.branch]:
            print(f"[PUSH] Already pushed: {self.git_repo_dir}")
            return True

        print(f"{Fore.LIGHTYELLOW_EX}[GIT PUSH] {self.git_repo_dir}{Fore.RESET}")

        # Try pushing until it is fixed
        while True:
            max_attempts: int = 2
            for attempt in range(max_attempts):
                print()
                print("[RUN] git push")

                if subprocess.call(["git", "push"]) == 0:
                    print()
                    print(
                        f"{Fore.GREEN}[PUSH] git commit and push were "
                        f"SUCCESSFUL.{Fore.RESET}"
                    )
                    git_push_commit_refs[remote_url][self.branch] = (
                        self._get_first_line_cmd("git rev-parse --verify HEAD")
                    )
                    self.cache.set("git_push_commit_refs", git_push_commit_refs)
                    return True

                print()
                print(f"{Fore.RED}[PUSH] git push FAILED.{Fore.RESET}")

                if attempt == max_attempts - 1:
                    break

                print("Attempting to synchronize with the remote...")

                if not self._git_sync_with_remote():
                    break

            if not self.confirm("Push failed. Do you want to try again?"):
                return False

    def _git_sync_with_remote(self) -> bool:
        """
        Synchronize the local branch with the remote repository.

        :return: True if a new push attempt may be started, False if the
            synchronization failed and the retry loop must be left.
        :rtype: bool
        """
        try:
            subprocess.check_call(
                ["git", "rev-parse", "--symbolic-full-name", "HEAD@{u}"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            subprocess.check_call(["git", "fetch", "-a"])
        except subprocess.CalledProcessError as proc_err:
            print(f"Error: {proc_err}", file=sys.stderr)
            return False

        if subprocess.call(["git", "merge", "--ff-only"]) == 0:
            return True

        git_pull_cmd: list[str] = [
            "git",
            "pull",
            "--rebase",
            "--autostash",
        ]
        if not self.confirm(
            "Git failed to merge fast-forward. "
            "Do you want to run '" + subprocess.list2cmdline(git_pull_cmd) + "'?"
        ):
            return False

        if subprocess.call(git_pull_cmd) != 0:
            print("Error with 'git pull --rebase'...")
            return False

        return True

    def git_config_get(self, git_var: str, default_value: str = "") -> str:
        """
        Retrieve Git configuration variable.

        :param git_var: The configuration key to read.
        :type git_var: str
        :param default_value: Default to return on error.
        :type default_value: str
        :return: The Git config value.
        :rtype: str
        """
        try:
            return self._get_first_line_cmd(["git", "config", git_var])
        except subprocess.CalledProcessError:
            return default_value

    def _find_git_repo_dir(self) -> Path:
        """
        Locate top-level Git repository directory.

        :return: Path to repository directory.
        :rtype: Path
        """
        try:
            repo_dir: Path = Path(
                self._get_first_line_cmd("git rev-parse --show-toplevel", check=True)
            )
            if not repo_dir.is_dir():
                print(
                    f"Error: The Git repository '{repo_dir}' is not a directory",
                    file=sys.stderr,
                )
                sys.exit(1)
            return repo_dir
        except subprocess.CalledProcessError as proc_err:
            print(f"Error: {proc_err}", file=sys.stderr)
            sys.exit(1)

    def _count_commits(self) -> int:
        """
        Count commits in current branch.

        :return: Commit count.
        :rtype: int
        """
        output: str = self._get_first_line_cmd("git rev-list --all --count")
        return int(output) if output.isdigit() else 0

    def _get_first_line_cmd(
        self,
        cmd: str | list[str],
        **kwargs: Any,  # noqa: ANN401 (subprocess args)
    ) -> str:
        """
        Execute command and fetch first output line.

        :param cmd: Command to run.
        :type cmd: Union[str, list[str]]
        :param kwargs: Additional arguments for subprocess.
        :type kwargs: Any
        :return: First line of output.
        :rtype: str
        """
        output: list[str] = self._run(cmd, **kwargs)
        try:
            return output[0]
        except IndexError:
            return ""

    def _run(
        self,
        command: str | list[str],
        check: bool = False,  # noqa: FBT001, FBT002
        text: bool = True,  # noqa: FBT001, FBT002
    ) -> list[str]:
        """
        Execute command.

        :param command: Command to run.
        :type command: Union[str, list[str]]
        :param check: Check return code flag.
        :type check: bool
        :param text: Text mode flag.
        :type text: bool
        :return: Output lines.
        :rtype: list[str]
        """
        if isinstance(command, str):
            command_list: list[str] = shlex.split(command)
        else:
            command_list = command
        result: subprocess.CompletedProcess[Any] = subprocess.run(
            command_list, stdout=subprocess.PIPE, check=check, text=text
        )
        if text:
            return str(result.stdout).splitlines()
        return []

    def git_add(self) -> None:
        """Interactive file addition to Git index."""
        list_untracked_files: list[str] = self._run(
            [
                "git",
                "-C",
                str(self.git_repo_dir),
                "ls-files",
                "--others",
                "--exclude-standard",
            ]
        )
        list_untracked_files = remove_matching_filenames(
            list_untracked_files,
            IGNORE_FILENAMES_REGEX,
        )
        untracked_paths: list[str] = [
            str(self.git_repo_dir / item) for item in list_untracked_files
        ]
        if untracked_paths:
            print("Git repository:", self.git_repo_dir)
            print()
            print("Files:")
            for untracked_file in untracked_paths:
                print(" ", replace_home_with_tilde(Path(untracked_file)))

            print()
            while True:
                try:
                    answer: str = pt_prompt("git add? [y,n] ")
                except (KeyboardInterrupt, EOFError):
                    print()
                    sys.exit(1)

                answer = answer.strip().lower()
                if answer == "y":
                    self._run(["git", "add", *untracked_paths])
                    break

                if answer == "n":
                    break

    @staticmethod
    def _get_default_shell() -> str | None:
        """
        Return the default shell path for the current platform.

        On Windows, the shell is taken from the COMSPEC environment variable, defaulting
        to cmd.exe. On Unix-like systems, the SHELL environment variable is used when it
        points to an existing binary, falling back to the user's login shell from the
        password database and then to sh.
        """
        if sys.platform == "win32":
            comspec: str = os.environ.get("COMSPEC", "cmd.exe")
            return shutil.which(comspec) or comspec

        os_shell: str | None = os.environ.get("SHELL")
        if os_shell and shutil.which(os_shell):
            return os_shell

        try:
            shell: str = pwd.getpwuid(os.getuid()).pw_shell
        except KeyError:
            # The current user has no password database entry (for
            # example, when running inside a container with an arbitrary
            # UID).
            shell = ""

        if shell and shutil.which(shell):
            return shell

        shell_which = shutil.which("sh")
        return shell_which or None

    def _run_shell(self) -> None:
        """
        Launch an interactive shell in the repository directory.

        The shell is selected by _get_default_shell(). Control returns
        to the commit message prompt when the shell exits.
        """
        shell = self._get_default_shell()
        if shell:
            print(
                f"{Fore.LIGHTYELLOW_EX}[SHELL] {shell} "
                f"({self.git_repo_dir}){Fore.RESET}"
            )
            subprocess.call([shell], cwd=self.git_repo_dir)
        else:
            print(
                f"{Fore.RED}Error: The shell was not found on the system.{Fore.RESET}"
            )

    def _show_diff(self) -> None:
        """Display the git diff for the current repository or specified files."""
        if self.amount_commits > 0:
            # Diff against HEAD shows both staged and unstaged changes
            cmd: list[str] = [
                "git",
                "--paginate",
                "diff",
                "--diff-filter=d",
                "--color",
                "HEAD",
            ]
            cmd.extend(GIT_DIFF_OPTS)

            if self.args.files:
                if "--" not in cmd:
                    cmd.append("--")
                cmd.extend(self.args.files)

            with contextlib.suppress(subprocess.CalledProcessError):
                subprocess.check_call(cmd)

            # Reset terminal attributes to prevent terminal corruption
            sys.stdout.write(Style.RESET_ALL)
            sys.stdout.flush()

    def diff_and_get_commit_message(self) -> str:
        """
        Display diff and prompt user for a commit message.

        :return: Commit message.
        :rtype: str
        """
        self._show_diff()

        git_name: str = self.git_config_get("user.name", "Unknown")
        git_author: str = f"{git_name}"

        prompt: str = "Commit message: "
        if self.amount_commits > 0:
            prompt = self.git_repo_dir.name + f" ({self.branch}): {git_author}> "

        commit_message: str = self.prompt_git_commit_message(prompt, "")

        logger.debug("[DEBUG] Commit message: %s", commit_message)

        return commit_message

    def _reset_hard(self) -> bool:
        """
        Safely execute git reset --hard HEAD with confirmation.

        :return: True if the commit prompt should be skipped, False to continue.
        :rtype: bool
        """
        # Check if HEAD exists (repository has at least one commit)
        if (
            subprocess.call(
                ["git", "rev-parse", "--verify", "HEAD"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            != 0
        ):
            print(
                f"{Fore.RED}Error: Repository does not have any commits yet "
                f"(HEAD is unborn).{Fore.RESET}"
            )
            return False

        # Check specifically for tracked modifications (staged or unstaged)
        if (
            subprocess.call(
                ["git", "diff-index", "--quiet", "HEAD", "--"],
                stderr=subprocess.DEVNULL,
            )
            == 0
        ):
            print("No tracked changes to reset (only untracked files are present).")
            return True

        # Preview the files that will be discarded
        print("The following tracked changes will be permanently discarded:")
        print("-" * 60)
        subprocess.call(["git", "status", "--short", "--untracked-files=no"])
        print("-" * 60)

        # Prompt for confirmation using the existing confirm() method
        if not self.confirm("Are you sure you want to run 'git reset --hard HEAD'?"):
            print("Reset aborted.")
            return False

        # Execute the reset
        try:
            subprocess.check_call(["git", "reset", "--hard", "HEAD"])
            print(
                f"{Fore.GREEN}[RESET] git reset --hard HEAD was successful.{Fore.RESET}"
            )
            return True
        except subprocess.CalledProcessError:
            print(f"{Fore.RED}[RESET] git reset --hard HEAD failed.{Fore.RESET}")
            sys.exit(1)

    def prompt_git_commit_message(self, prompt: str, commit_message: str) -> str:
        """
        Interactive loop prompting for a commit message.

        :param prompt: Command line prompt string.
        :type prompt: str
        :param commit_message: Initial default value.
        :type commit_message: str
        :return: Final commit message.
        :rtype: str
        """
        while True:
            start_time: float = time.monotonic()
            try:
                commit_message = self.prompt_manager.prompt_input(
                    prompt=prompt,
                    complete_with=["/diff", "/edit", "/reset", "/shell", "/skip"],
                ).strip()
            except (KeyboardInterrupt, EOFError):
                print()
                sys.exit(1)
            elapsed_time: float = time.monotonic() - start_time

            if commit_message == "/diff":
                self._show_diff()
                continue

            if commit_message == "/shell":
                self._run_shell()
                continue

            if commit_message == "/reset":
                if self._reset_hard():
                    return "/skip"
                continue

            if commit_message in ("/edit", "/skip"):
                break

            if commit_message == "":
                continue

            if len(commit_message) < MIN_COMMIT_MESSAGE_SIZE:
                print("Error: the commit message is too short.")
                print()
                continue

            if len(commit_message) < SHORT_COMMIT_MESSAGE_SIZE:
                if not self.confirm(
                    f"The commit message is short ({len(commit_message)} chars). "
                    "Commit?"
                ):
                    continue
            elif elapsed_time >= PROMPT_IDLE_TIMEOUT and not self.confirm(
                f"The prompt was idle for more than {int(PROMPT_IDLE_TIMEOUT / 60)} "
                "minutes. Commit?"
            ):
                continue

            break

        return commit_message

    @staticmethod
    def confirm(prompt: str) -> bool:
        """
        Ask a yes or no question.

        :param prompt: The prompt to present to the user.
        :type prompt: str
        :return: A boolean corresponding to yes or no.
        :rtype: bool
        """
        while True:
            try:
                answer: str = pt_prompt(f"{prompt} [y,n] ")
            except (KeyboardInterrupt, EOFError):
                print()
                sys.exit(1)

            answer = answer.strip().lower()
            if answer not in ["y", "n"]:
                continue

            return answer == "y"
