"""Tests for the program entry point, in process and as a real subprocess."""

import argparse
import os
import subprocess
import sys
from io import BytesIO, StringIO, TextIOWrapper
from pathlib import Path

import pytest

import book_analyzer.__main__ as main_module
from book_analyzer.__main__ import (
    EXIT_BROKEN_PIPE,
    EXIT_INTERRUPTED,
    EXIT_OK,
    EXIT_REJECTED,
    EXIT_USAGE,
    entry,
    main,
    target_size,
)

SRC = str(Path(__file__).resolve().parent.parent / "src")


def run_module(*args: str, stdin: str = "") -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONPATH": SRC}
    return subprocess.run(
        [sys.executable, "-m", "book_analyzer", *args],
        input=stdin,
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        check=False,
    )


def stdin_of(text: str) -> TextIOWrapper:
    """A text stream like the real `sys.stdin` (so `reconfigure`, which #9 may call, works)."""
    return TextIOWrapper(BytesIO(text.encode()), encoding="utf-8")


class TestMainInProcess:
    def test_explicit_argv(
        self,
        monkeypatch: pytest.MonkeyPatch,
        sample_input_clean: str,
        sample_expected: str,
    ) -> None:
        stdout = StringIO()
        monkeypatch.setattr(sys, "stdin", stdin_of(sample_input_clean))
        monkeypatch.setattr(sys, "stdout", stdout)
        assert main(["200"]) == EXIT_OK
        assert stdout.getvalue() == sample_expected

    def test_default_argv_is_sys_argv(self, monkeypatch: pytest.MonkeyPatch) -> None:
        stdout = StringIO()
        monkeypatch.setattr(sys, "argv", ["book-analyzer", "2"])
        monkeypatch.setattr(sys, "stdin", stdin_of("1 A a S 1.50 2\n"))
        monkeypatch.setattr(sys, "stdout", stdout)
        assert main() == EXIT_OK
        assert stdout.getvalue() == "1 B 3.00\n"

    @pytest.mark.parametrize(("flag", "line_buffering"), [([], False), (["--line-buffered"], True)])
    def test_line_buffered(
        self, monkeypatch: pytest.MonkeyPatch, flag: list[str], line_buffering: bool
    ) -> None:
        stdout = TextIOWrapper(BytesIO(), encoding="utf-8")
        monkeypatch.setattr(sys, "stdin", stdin_of(""))
        monkeypatch.setattr(sys, "stdout", stdout)
        assert main([*flag, "1"]) == EXIT_OK
        assert stdout.line_buffering is line_buffering

    def test_usage_error(self, capsys: pytest.CaptureFixture[str]) -> None:
        assert main(["0"]) == EXIT_USAGE
        out, err = capsys.readouterr()
        assert out == ""
        assert err.startswith("usage: book-analyzer [-h]")
        assert "must be a positive integer, not '0'" in err

    def test_help(self, capsys: pytest.CaptureFixture[str]) -> None:
        assert main(["--help"]) == EXIT_OK
        out, err = capsys.readouterr()
        assert out.startswith("usage: book-analyzer [-h]")
        assert "TARGET_SIZE" in out
        assert err == ""

    @pytest.mark.parametrize(("flags", "status"), [([], EXIT_OK), (["--strict"], EXIT_REJECTED)])
    def test_strict(self, monkeypatch: pytest.MonkeyPatch, flags: list[str], status: int) -> None:
        monkeypatch.setattr(sys, "stdin", stdin_of("bad\n1 A a S 1.00 1\n"))
        monkeypatch.setattr(sys, "stdout", StringIO())
        monkeypatch.setattr(sys, "stderr", StringIO())
        assert main([*flags, "1"]) == status

    def test_max_warnings_reaches_run(self, monkeypatch: pytest.MonkeyPatch) -> None:
        stderr = StringIO()
        monkeypatch.setattr(sys, "stdin", stdin_of("bad\nworse\n"))
        monkeypatch.setattr(sys, "stdout", StringIO())
        monkeypatch.setattr(sys, "stderr", stderr)
        assert main(["--max-warnings", "0", "1"]) == EXIT_OK
        assert stderr.getvalue() == "book-analyzer: rejected 2 of 2 messages, 0 shown\n"

    @pytest.mark.parametrize("text", ["-1", "+1", "1.5", "", "two"])
    def test_invalid_max_warnings(self, capsys: pytest.CaptureFixture[str], text: str) -> None:
        assert main(["--max-warnings", text, "1"]) == EXIT_USAGE
        assert "must be a whole number" in capsys.readouterr().err

    def test_interrupt(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def interrupted(**kwargs: object) -> None:
            raise KeyboardInterrupt

        monkeypatch.setattr(main_module, "run", interrupted)
        assert main(["1"]) == EXIT_INTERRUPTED

    def test_broken_pipe_discards_stdout_and_stderr(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        def broken_pipe(**kwargs: object) -> None:
            print("lost", file=sys.stdout)
            print("lost", file=sys.stderr)
            raise BrokenPipeError

        monkeypatch.setattr(main_module, "run", broken_pipe)
        with (tmp_path / "out").open("w") as out, (tmp_path / "err").open("w") as err:
            monkeypatch.setattr(sys, "stdout", out)
            monkeypatch.setattr(sys, "stderr", err)
            assert main(["1"]) == EXIT_BROKEN_PIPE
        # both descriptors now point at /dev/null, so the buffered text never reaches the files
        assert (tmp_path / "out").read_text() == ""
        assert (tmp_path / "err").read_text() == ""

    def test_broken_pipe_without_file_descriptors(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def broken_pipe(**kwargs: object) -> None:
            raise BrokenPipeError

        monkeypatch.setattr(main_module, "run", broken_pipe)
        monkeypatch.setattr(sys, "stdout", StringIO())  # fileno() raises
        monkeypatch.setattr(sys, "stderr", None)  # as under pythonw
        assert main(["1"]) == EXIT_BROKEN_PIPE

    def test_entry_exits_with_the_status_main_returns(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(main_module, "main", lambda: EXIT_INTERRUPTED)
        with pytest.raises(SystemExit) as exit_info:
            entry()
        assert exit_info.value.code == EXIT_INTERRUPTED


class TestTargetSize:
    @pytest.mark.parametrize(("text", "size"), [("1", 1), ("200", 200), ("0005", 5)])
    def test_valid(self, text: str, size: int) -> None:
        assert target_size(text) == size

    @pytest.mark.parametrize(
        "text", ["0", "-5", "+5", " 5", "5 ", "5_0", "1.5", "1e3", "", "abc", "\u0665"]
    )
    def test_invalid(self, text: str) -> None:
        with pytest.raises(argparse.ArgumentTypeError, match="must be a positive integer"):
            target_size(text)


class TestSubprocess:
    def test_sample(self, sample_input_clean: str, sample_expected: str) -> None:
        result = run_module("200", stdin=sample_input_clean)
        assert result.returncode == 0
        assert result.stdout == sample_expected
        assert result.stderr == ""

    def test_empty_stdin(self) -> None:
        result = run_module("1")
        assert (result.returncode, result.stdout, result.stderr) == (0, "", "")

    def test_na_output(self) -> None:
        result = run_module("5", stdin="1 A a S 1.00 1\n")
        assert (result.returncode, result.stdout, result.stderr) == (0, "", "")

    def test_warning_is_on_stderr(self) -> None:
        result = run_module("1", stdin="1 A a S 1.00 1\nbad\n")
        assert result.returncode == 0
        assert result.stdout == "1 B 1.00\n"
        assert "warning" in result.stderr.lower()
