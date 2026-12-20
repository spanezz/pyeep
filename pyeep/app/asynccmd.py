import abc
import argparse
import asyncio
import inspect
import logging
import shlex
import datetime as dt
import time as tm
from collections import deque
from collections.abc import Awaitable, Callable, Sequence
from functools import cached_property
from pathlib import Path
from types import GenericAlias, UnionType
from typing import Any, override, Unpack

import pydantic
import prompt_toolkit
from prompt_toolkit import (
    Application,
    PromptSession,
    application,
    layout,
    widgets,
    print_formatted_text,
)
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.completion import WordCompleter
from prompt_toolkit.formatted_text import FormattedText, StyleAndTextTuples
from prompt_toolkit.key_binding import KeyBindings, KeyPressEvent
from prompt_toolkit.layout import containers, controls
from prompt_toolkit.layout.containers import AnyContainer
from prompt_toolkit.layout.layout import Layout
from prompt_toolkit.patch_stdout import patch_stdout
from prompt_toolkit.styles import Style

from pyeep.app.base import AppEventShutdown, BaseAppArgs
from pyeep.app.client import ClientApp

type AsyncCmdHandler = Callable[..., Awaitable[None]]

style = Style(
    [
        ("input-field", "bg:#000000 #ffffff"),
        ("error", "#dd0000"),
        ("log-time", "#7777ff"),
        ("log-path", "#bbbbbb"),
        ("log-name", "#77cccc"),
        ("log-level-notset", "#555555"),
        ("log-level-debug", "#00aa00"),
        ("log-level-info", "#77aa00"),
        ("log-level-warning", "#cccc00"),
        ("log-level-error", "#dd0000"),
        ("log-level-critical", "#dd0000 bold"),
    ]
)


class AsyncCmdQuit(BaseException):
    """Exception raised when the Cmd should quit."""


class AsyncCmdArgsError(BaseException):
    """Exception raised when a command was given an invalid argument."""


def _accepts_none(annotation: Any) -> bool:
    """Check if a type annotation accepts None as a value."""
    if isinstance(annotation, type(None)):
        return True
    elif isinstance(annotation, GenericAlias):
        return type(None) in annotation.__args__
    elif isinstance(annotation, UnionType):
        return type(None) in annotation.__args__
    return False


class AsyncCmd(abc.ABC):
    """Interactive shell."""

    def __init__(self, handler_object: object | None = None) -> None:
        """
        Initialize an AsyncCmd.

        :param handler_object: object that will be used to lookup cmd_* methods.
          Defaults to ``self``
        """
        #: Default prompt
        self.prompt: str = "> "
        #: Object that contains the cmd_* methods
        self.handler_object = (
            handler_object if handler_object is not None else self
        )
        #: Commands defined as cmd_* methods in the class
        self.commands: dict[str, AsyncCmdHandler] = {
            name[4:]: handler
            for name, handler in inspect.getmembers(
                self.handler_object, inspect.iscoroutinefunction
            )
            if name.startswith("cmd_")
        }

    @abc.abstractmethod
    async def prompt_user(self) -> str:
        """Prompt the user and return the line they entered."""

    @abc.abstractmethod
    async def print_error(self, message: str) -> None:
        """Output an error message."""

    async def get_prompt(self) -> str:
        """
        Return the user prompt.

        This is ``self.prompt`` by default, but you can override this function
        to make a more dynamic prompt.
        """
        return self.prompt

    async def default(self, command: str, args: list[str]) -> None:
        """Handle commands that do not have a ``cmd_*`` method."""
        await self.print_error(f"*** Unknown command: {command}")

    async def handle_eof(self) -> None:
        """Handle EOF on input."""
        raise AsyncCmdQuit()

    async def handle_handler(
        self, handler: AsyncCmdHandler, args: list[str]
    ) -> None:
        """
        Call the handler with the given argument list.

        Arguments are validated according to the handler's type annotations.
        """
        annotations = inspect.get_annotations(handler, eval_str=True)
        call_args: dict[str, Any] = {}
        for name, annotation in annotations.items():
            if name == "return":
                continue
            if not args:
                if not _accepts_none(annotation):
                    raise AsyncCmdArgsError(
                        f"Missing value for argument {name!r}"
                    )
                else:
                    call_args[name] = None
                    break

            validator = pydantic.TypeAdapter(annotation)
            try:
                call_args[name] = validator.validate_python(args[0])
            except ValueError as exc:
                raise AsyncCmdArgsError(
                    f"Error in argument {name!r}: " + str(exc)
                )
            args = args[1:]
        await handler(**call_args)

    async def handle_line(self, line: str) -> None:
        """Hande a line entered by the user."""
        line = line.strip()
        if not line:
            return

        parts = line.split(None, 1)
        command = parts[0]
        args: list[str] = []
        if len(parts) > 1:
            args = shlex.split(parts[1])

        if (handler := self.commands.get(command)) is None:
            await self.default(command, args)
        else:
            try:
                await self.handle_handler(handler, args)
            except AsyncCmdArgsError as exc:
                await self.handle_args_error(handler, exc)
            except Exception as e:
                await self.print_error(str(e))

    async def handle_args_error(
        self, handler: AsyncCmdHandler, exc: AsyncCmdArgsError
    ) -> None:
        await self.print_error(str(exc))

    async def async_cmdloop(self) -> None:
        """Input REPL loop."""
        try:
            while True:
                try:
                    line = await self.prompt_user()
                except EOFError:
                    await self.handle_eof()
                else:
                    await self.handle_line(line)
        except AsyncCmdQuit:
            pass


class PromptSessionAsyncCmd(AsyncCmd):
    """Concrete AsyncCmd based on PromptSession."""

    def __init__(self, handler_object: object | None = None) -> None:
        super().__init__(handler_object=handler_object)
        self.session: PromptSession[str] = PromptSession(
            completer=WordCompleter(list(self.commands.keys())),
            style=style,
        )

    def print(self, line: list[tuple[str, str]] | None = None) -> None:
        """Print formatted text to the terminal."""
        if line is None:
            print_formatted_text()
        else:
            print_formatted_text(FormattedText(line), style=style)

    @override
    async def prompt_user(self) -> str:
        with patch_stdout():
            return await self.session.prompt_async(await self.get_prompt())

    @override
    async def print_error(self, message: str) -> None:
        print(message)


class EventDisplayEntry(abc.ABC):
    """A renderable event to display in an EventDisplay."""

    #: Rendered content for this event
    rendered: StyleAndTextTuples

    #: Event timestamp
    timestamp: float

    def maybe_extend(self, other: "EventDisplayEntry") -> bool:
        """
        Try to update this event with information from another.

        :returns: True if it worked, False if the events are incompatible
        """
        return False


class EventDisplayLine(EventDisplayEntry):
    """Display a line of pre-rendered contents."""

    def __init__(self, line: StyleAndTextTuples) -> None:
        self.rendered = line
        self.timestamp = tm.time()


class EventDisplayCached(EventDisplayEntry, abc.ABC):
    """Use a @cached_property for rendered contents."""

    def clear_cache(self) -> None:
        """Clear the rendered cached property."""
        if hasattr(self, "rendered"):
            delattr(self, "rendered")

    @abc.abstractmethod
    def do_render(self) -> StyleAndTextTuples:
        """Perform rendering."""

    @cached_property
    def rendered(self) -> StyleAndTextTuples:
        return self.do_render()


class EventDisplayExtendable(EventDisplayCached, abc.ABC):
    """Event display that can be merged."""

    def __init__(self) -> None:
        self.count = 1

    def can_merge(self, other: "EventDisplayEntry") -> bool:
        return isinstance(other, self.__class__)

    def merge(self, other: "EventDisplayExtendable") -> None:
        """Merge with another event."""
        self.count += other.count
        self.timestamp = other.timestamp
        self.clear_cache()

    @override
    def maybe_extend(self, other: "EventDisplayEntry") -> bool:
        if not self.can_merge(other):
            return False
        self.merge(other)
        return True


class EventDisplayLogRecord(EventDisplayExtendable):
    def __init__(self, record: logging.LogRecord, message: str) -> None:
        super().__init__()
        self.record = record
        self.timestamp = record.created
        self.message = message

    @override
    def do_render(self) -> StyleAndTextTuples:
        level_name = self.record.levelname

        result: StyleAndTextTuples = [
            (
                "class:log-time",
                tm.strftime("%H:%M:%S", tm.localtime(self.record.created)),
            ),
            ("", " "),
            ("class:log-name", self.record.name),
            ("", " "),
            (
                "class:log-path",
                f"{self.record.filename}:{self.record.lineno}",
            ),
            ("", " "),
            (f"class:log-level-{level_name.lower()}", level_name),
            ("", " "),
            ("", self.message),
        ]
        if self.count > 1:
            result.append(("", f"[{self.count}]"))
        return result

    @override
    def can_merge(self, other: "EventDisplayEntry") -> bool:
        if not isinstance(other, EventDisplayLogRecord):
            return False
        if (tag := getattr(self.record, "tag", None)) is None:
            return False
        if (other_tag := getattr(other.record, "tag", None)) is None:
            return False
        if tag != other_tag:
            return False
        return True

    @override
    def merge(self, other: EventDisplayExtendable) -> None:
        super().merge(other)
        assert isinstance(other, EventDisplayLogRecord)
        self.record = other.record
        self.message = other.message


class EventDisplay:
    """Display a scrolling log of events."""

    container_style: str = ""
    show_scrollbar: bool = True

    def __init__(self, merge_window_size: int = 0) -> None:
        # Control and window.
        self.control = controls.FormattedTextControl(
            self._render, focusable=False
        )
        self.window = containers.Window(
            content=self.control,
            style=self.container_style,
            right_margins=[
                layout.margins.ConditionalMargin(
                    margin=layout.margins.ScrollbarMargin(display_arrows=True),
                    filter=prompt_toolkit.filters.Condition(
                        lambda: self.show_scrollbar
                    ),
                ),
            ],
            dont_extend_height=False,
        )
        self.merge_window_size = merge_window_size
        # TODO: clip to the actual term window height
        # TODO: or clip to the screen height if we cannot get the term window
        #       height
        # TODO: recreate the deque with a different maxlen if the window height
        #       has changed
        self.events: deque[EventDisplayEntry] = deque(maxlen=100)

    def _render(self) -> StyleAndTextTuples:
        result: StyleAndTextTuples = []
        for event in self.events:
            result.extend(event.rendered)
            result.append(("", "\n"))
        result.append(("[SetCursorPosition]", ""))
        return result

    def maybe_extend(self, event: EventDisplayEntry) -> bool:
        """Try extending the last entries with a new event."""
        if self.merge_window_size == 0:
            return False

        # Try the last 3 events
        sort_window_size: int
        for i in range(min(self.merge_window_size, len(self.events))):
            logged_event = self.events[-1 - i]
            if logged_event.maybe_extend(event):
                sort_window_size = i + 1
                break
        else:
            return False

        if sort_window_size > 1:
            # We extended one of the last entries: sort the affected tail
            sort_window: list[EventDisplayEntry] = [
                self.events.pop() for _ in range(sort_window_size)
            ]
            sort_window.sort(key=lambda e: e.timestamp)
            self.events.extend(sort_window)

        return True

    def add_event(self, event: EventDisplayEntry) -> None:
        if not self.maybe_extend(event):
            self.events.append(event)
        self._invalidate()

    def add_line(self, line: StyleAndTextTuples) -> None:
        self.add_event(EventDisplayLine(line))

    def _invalidate(self) -> None:
        if app := application.current.get_app_or_none():
            app.invalidate()

    def __pt_container__(self) -> containers.Container:
        return self.window


class ApplicationAsyncCmd(AsyncCmd):
    """Concrete AsyncCmd based on Application."""

    def __init__(self, handler_object: object | None = None) -> None:
        """
        Initialize an ApplicationAsyncCmd.

        :param handler_object: object that will be used to lookup cmd_* methods
        """
        super().__init__(handler_object=handler_object)
        self.term = EventDisplay()
        self.cmdline = widgets.TextArea(
            height=1,
            prompt=self.prompt,
            style="class:input-field",
            multiline=False,
            wrap_lines=False,
            completer=WordCompleter(list(self.commands.keys())),
        )
        self.cmdline.accept_handler = self.accept_line
        root_container = containers.HSplit(self.get_main_widgets())
        layout = Layout(root_container, focused_element=self.cmdline)

        kb = KeyBindings()

        @kb.add("c-c")
        @kb.add("c-q")
        @kb.add("c-d")
        def _(event: KeyPressEvent) -> None:
            "Pressing Ctrl-Q or Ctrl-C will exit the user interface."
            event.app.exit()

        self.application: Application[str] = Application(
            layout=layout,
            key_bindings=kb,
            style=style,
            mouse_support=True,
            full_screen=True,
        )

    def get_main_widgets(self) -> Sequence[AnyContainer]:
        return [
            self.term,
            widgets.HorizontalLine(),
            self.cmdline,
        ]

    async def accept_line_async(self, line: str) -> None:
        self.term.add_line([("", f"> {line}")])

        try:
            await self.handle_line(line)
        except AsyncCmdQuit:
            self.application.exit()

    def accept_line(self, buffer: Buffer) -> bool:
        asyncio.run_coroutine_threadsafe(
            self.accept_line_async(buffer.text), asyncio.get_running_loop()
        )
        return False

    @override
    async def prompt_user(self) -> str:
        raise NotImplementedError("Prompting is done in another way")

    @override
    async def handle_args_error(
        self, handler: AsyncCmdHandler, exc: AsyncCmdArgsError
    ) -> None:
        await self.print_error(str(exc))
        self.term.add_line([])
        self.term.add_line([("", "Usage:")])
        self.term.add_line([])
        await self.print_usage(handler)

    @override
    async def print_error(self, message: str) -> None:
        self.term.add_line([("#ff0000", message)])

    async def print_usage(self, handler: AsyncCmdHandler) -> None:
        """Print the usage for the given command."""
        if doc := inspect.getdoc(handler):
            for line in doc.splitlines():
                self.term.add_line([("", line)])
        else:
            self.term.add_line([("", "No documentation available")])

    @override
    async def async_cmdloop(self) -> None:
        await self.application.run_async()


class PromptToolkitLogHandler(logging.Handler):
    """Log handler for colored log output."""

    @override
    def emit(self, record: logging.LogRecord) -> None:
        message = self.format(record)

        time = (
            "class:log-time",
            tm.strftime("%H:%M:%S", tm.localtime(record.created)),
        )
        logname = ("class:log-name", record.name)
        fname = ("class:log-path", f"{record.filename}:{record.lineno}")
        level_name = record.levelname
        level = (f"class:log-level-{level_name.lower()}", level_name)

        print_formatted_text(
            FormattedText(
                [
                    time,
                    ("", " "),
                    logname,
                    ("", " "),
                    fname,
                    ("", " "),
                    level,
                    ("", " "),
                    ("", message),
                ]
            ),
            style=style,
        )


class ApplicationAsyncCmdLogHandler(logging.Handler):
    """Log handler for colored log output."""

    def __init__(
        self, level: int | str = logging.NOTSET, *, term: EventDisplay
    ) -> None:
        super().__init__(level)
        self.term = term

    @override
    def emit(self, record: logging.LogRecord) -> None:
        message = self.format(record)
        self.term.add_event(EventDisplayLogRecord(record, message))


class ApplicationAsyncCmdClientApp[T: AsyncCmd = AsyncCmd](ClientApp):
    """Client App with an ApplicationAsyncCmd interface."""

    interface_class: type[T] = ApplicationAsyncCmd
    interface: T

    def __init__(self, **kwargs: Unpack[BaseAppArgs]) -> None:
        super().__init__(**kwargs)
        self.interface = self.interface_class(handler_object=self)

    @override
    @classmethod
    def argparser(
        cls, description: str | None = None
    ) -> argparse.ArgumentParser:
        parser = super().argparser(description)
        parser.add_argument(
            "--logfile", type=Path, help="Write logs to this file, too."
        )
        return parser

    @override
    def setup_logging(self) -> None:
        """Set up the logging module for this application."""
        FORMAT = "%(name)s %(message)s"
        if self.args.debug:
            log_level = logging.DEBUG
        elif self.args.verbose:
            log_level = logging.INFO
        else:
            log_level = logging.WARN

        handlers: list[logging.Handler] = [
            ApplicationAsyncCmdLogHandler(term=self.interface.term)
        ]
        if self.args.logfile:
            handlers.append(logging.FileHandler(self.args.logfile))

        logging.basicConfig(level=log_level, handlers=handlers, format=FORMAT)

    async def main_welcome_user(self) -> None:
        """Show a user welcome when the app is started."""
        await self.cmd_help(None)
        self.interface.term.add_line([])

    async def main_cmd_task(self) -> None:
        """Main user interface event loop."""
        await self.main_welcome_user()
        await self.interface.async_cmdloop()
        await self.main_event_queue.put(AppEventShutdown("User quit"))

    @override
    async def init(self) -> None:
        await super().init()
        await self.start_task(self.main_cmd_task())

    async def cmd_quit(self) -> None:
        """Quit the program."""
        raise AsyncCmdQuit()

    async def cmd_help(self, arg: str | None) -> None:
        """Show available commands."""
        handler: AsyncCmdHandler | None
        if arg is None:
            self.interface.term.add_line(
                [
                    ("", "Welcome to "),
                    ("bold", self.name),
                    ("", ". Commands available:"),
                ]
            )
            self.interface.term.add_line([])
            for name, handler in sorted(self.interface.commands.items()):
                if handler.__doc__ is None:
                    summary = "Description not available."
                else:
                    summary = handler.__doc__.strip().split("\n", 1)[0].strip()
                self.interface.term.add_line(
                    [("", "* "), ("bold", name), ("", ": "), ("", summary)]
                )
        elif (handler := self.interface.commands.get(arg)) is None:
            self.interface.term.add_line(
                [("class:error", f"Command {arg!r} not found.")]
            )
        else:
            await self.interface.print_usage(handler)


class PromptSessionClientApp(ClientApp):
    """Client App with an ApplicationAsyncCmd interface."""

    def __init__(self, **kwargs: Unpack[BaseAppArgs]) -> None:
        super().__init__(**kwargs)
        self.interface = PromptSessionAsyncCmd(handler_object=self)

    @override
    @classmethod
    def argparser(
        cls, description: str | None = None
    ) -> argparse.ArgumentParser:
        parser = super().argparser(description)
        parser.add_argument(
            "--logfile", type=Path, help="Write logs to this file, too."
        )
        return parser

    @override
    def setup_logging(self) -> None:
        """Set up the logging module for this application."""
        FORMAT = "%(name)s %(message)s"
        if self.args.debug:
            log_level = logging.DEBUG
        elif self.args.verbose:
            log_level = logging.INFO
        else:
            log_level = logging.WARN

        handlers: list[logging.Handler] = [PromptToolkitLogHandler()]
        if self.args.logfile:
            handlers.append(logging.FileHandler(self.args.logfile))

        logging.basicConfig(level=log_level, handlers=handlers, format=FORMAT)

    async def main_welcome_user(self) -> None:
        """Show a user welcome when the app is started."""
        await self.cmd_help(None)
        print_formatted_text()

    async def main_cmd_task(self) -> None:
        """Main user interface event loop."""
        await self.main_welcome_user()
        await self.interface.async_cmdloop()
        await self.main_event_queue.put(AppEventShutdown("User quit"))

    @override
    async def init(self) -> None:
        await super().init()
        await self.start_task(self.main_cmd_task())

    async def cmd_quit(self) -> None:
        """Quit the program."""
        raise AsyncCmdQuit()

    async def cmd_help(self, arg: str | None) -> None:
        """Show available commands."""
        handler: AsyncCmdHandler | None
        if arg is None:
            self.interface.print(
                [
                    ("", "Welcome to "),
                    ("bold", self.name),
                    ("", ". Commands available:"),
                ]
            )
            self.interface.print()
            for name, handler in sorted(self.interface.commands.items()):
                if handler.__doc__ is None:
                    summary = "Description not available."
                else:
                    summary = handler.__doc__.strip().split("\n", 1)[0].strip()
                self.interface.print(
                    [("", "* "), ("bold", name), ("", ": "), ("", summary)]
                )
        elif (handler := self.interface.commands.get(arg)) is None:
            print_formatted_text(
                [("class:error", f"Command {arg!r} not found.")]
            )
        else:
            await self.interface.print_usage(handler)
