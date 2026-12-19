import abc
import asyncio
import logging
import threading
from typing import override
from warnings import warn

import jack

from .messages import MIDIMessage


class JackHandler(abc.ABC):
    """Handler that runs in JackClient's process function."""

    jack_client: jack.Client

    def __init__(self, *, name: str) -> None:
        """
        Initialize a JackHandler.

        :param name: name to use to identify the handler
        """
        self.name = name

    def register(self, client: "JackClient") -> None:
        """Set the JACK client when this handler is registered."""
        self.jack_client = client.jack_client

    @abc.abstractmethod
    def jack_process(self, frames: int) -> None:
        """
        JACK process function.

        This runs in JACK's realtime thread.
        """

    def jack_xrun(self, delayed_usecs: float) -> None:
        """Notify a JACK xrun."""
        # Do nothing by default

    def jack_samplerate(self, samplerate: int) -> None:
        """Notify a JACK samplerate change."""
        # Do nothing by default


class HandlerFailed:
    """Signal that a handler process function failed."""

    def __init__(self, handler: JackHandler, exc: Exception) -> None:
        self.handler = handler
        self.exc = exc


class JackClient:
    """Wrap a Jack Client allowing to hook multiple process functions."""

    def __init__(self, jack_name: str, log: logging.Logger) -> None:
        """
        Initialize a JackClient.

        :param jack_name: Jack client name
        """
        self.name = jack_name
        self.log = log
        self.jack_handlers: list[JackHandler] = []
        self.jack_handlers_lock = threading.Lock()
        self.jack_client = jack.Client(self.name)
        self.jack_client.set_process_callback(self.jack_process)
        self.jack_client.set_xrun_callback(self.jack_xrun)
        self.jack_client.set_samplerate_callback(self.jack_samplerate)
        self.samplerate = self.jack_client.samplerate
        self.failed_queue: asyncio.Queue[HandlerFailed] = asyncio.Queue()
        self.aioloop: asyncio.AbstractEventLoop

    def _notify_failed_handler(
        self, handler: JackHandler, exc: Exception
    ) -> None:
        asyncio.run_coroutine_threadsafe(
            self.failed_queue.put(HandlerFailed(handler, exc)), self.aioloop
        )

    def jack_xrun(self, delayed_usecs: float) -> None:
        """
        Handle a xrun.

        This runs in a jack non-realtime thread.
        """
        self.log.warning("JACK xrun %fµsecs", delayed_usecs)
        with self.jack_handlers_lock:
            for handler in self.jack_handlers:
                handler.jack_xrun(delayed_usecs)

    def jack_samplerate(self, samplerate: int) -> None:
        """
        Handle a samplerate change.

        This runs in a jack non-realtime thread.
        """
        self.log.warning("JACK samplerate changed to %d", samplerate)
        with self.jack_handlers_lock:
            for handler in self.jack_handlers:
                handler.jack_samplerate(samplerate)

    def jack_process(self, frames: int) -> None:
        """
        JACK process function.

        This runs in JACK's realtime thread.
        """
        with self.jack_handlers_lock:
            for handler in self.jack_handlers:
                try:
                    handler.jack_process(frames)
                except Exception as exc:
                    self._notify_failed_handler(handler, exc)

    def add_handler(self, handler: JackHandler) -> None:
        """
        Add a JACK handler to be called in the JACK process function.

        The function is idempotent: adding a handler multiple times is the same
        as adding it only once.
        """
        with self.jack_handlers_lock:
            if handler not in self.jack_handlers:
                handler.register(self)
                self.jack_handlers.append(handler)

    def remove_handler(self, handler: JackHandler) -> None:
        """
        Remove a JACK handler.

        If it is not present, nothing will happen.
        """
        with self.jack_handlers_lock:
            try:
                self.jack_handlers.remove(handler)
            except ValueError:
                pass

    async def main(self) -> None:
        """Connect to Jack and run handlers."""
        self.aioloop = asyncio.get_running_loop()
        with self.jack_client:
            self.log.info("JACK client started")
            while True:
                evt = await self.failed_queue.get()
                self.log.error(
                    "JACK handler %s failed: %s",
                    evt.handler.name,
                    evt.exc,
                    exc_info=evt.exc,
                )
                self.remove_handler(evt.handler)


class MIDIInputHandler(abc.ABC):
    """Handler that processes incoming MIDI messages."""

    def __init__(self, *, name: str) -> None:
        """
        Initialize a MIDIOutputHandler.

        :param name: name to use to identify the handler
        """
        self.name = name

    def register_input(self, midi_input: "MIDIInput") -> None:
        """Set the MIDI input when this handler is registered."""
        self.midi_input = midi_input

    @abc.abstractmethod
    def midi_process_input(self, messages: list[MIDIMessage]) -> None:
        """
        Process an incoming MIDI message.

        This runs in JACK's realtime thread.
        """


class MIDIHandler(MIDIInputHandler):
    """Legacy interface, now renamed to MIDIInputHandler."""

    def __init__(self, *, name: str) -> None:
        super().__init__(name=name)
        warn("Use MIDIInputHandler instead", DeprecationWarning, stacklevel=2)

    @abc.abstractmethod
    def midi_process(self, messages: list[MIDIMessage]) -> None:
        """Legacy interface."""

    @override
    def midi_process_input(self, messages: list[MIDIMessage]) -> None:
        """Compatibility interface."""
        warn(
            "Use MIDIInputHandler.midi_process_input",
            DeprecationWarning,
            stacklevel=2,
        )
        return self.midi_process(messages)

    def register(self, midi_input: "MIDIInput") -> None:
        super().register_input(midi_input)

    @override
    def register_input(self, midi_input: "MIDIInput") -> None:
        """Compatibility interface."""
        warn(
            "Use MIDIInputHandler.midi_process_input",
            DeprecationWarning,
            stacklevel=2,
        )
        return self.register(midi_input)


class MIDIInput(JackHandler):
    """JACK handler dispatching MIDI input."""

    def __init__(
        self,
        name: str = "MIDI input",
        connect_all_ports: bool | None = None,
        process_when_no_messages: bool = False,
    ) -> None:
        """
        Initialize a MIDI input port.

        :param name: Pyeep JackHandler name.
        :param process_when_no_messages: set to True to call MIDIOutputHandlers
          also when there are no incoming messages
        """
        super().__init__(name=name)
        self.connect_all_ports: bool
        if connect_all_ports is None:
            warn(
                "Please use connect_all_ports=False,"
                " as it will become the new default",
                DeprecationWarning,
                stacklevel=2,
            )
            self.connect_all_ports = True
        else:
            self.connect_all_ports = connect_all_ports
        self.process_when_no_messages = process_when_no_messages

    @override
    def register(self, client: "JackClient") -> None:
        super().register(client)
        self.port = self.jack_client.midi_inports.register(self.name)
        self.midi_handlers: set[MIDIInputHandler] = set()
        self.midi_handlers_lock = threading.Lock()
        if self.connect_all_ports:
            self.connect_to_all()

    def connect_to(self, port_name: str) -> bool:
        """
        Try to connect this input to the named port.

        :returns: True if the port was found and connected, False otherwise
        """
        output_port: jack.MidiPort | None = None
        for port in self.jack_client.get_ports(is_midi=True, is_output=True):
            if port.shortname == port_name:
                assert isinstance(port, jack.MidiPort)
                output_port = port
                break
        if output_port is None:
            return False
        self.jack_client.connect(output_port, self.port)
        return True

    def connect_to_all(self) -> None:
        """Try to connect to all available MIDI output ports."""
        # Connect to all midi output ports
        for port in self.jack_client.get_ports(is_midi=True, is_output=True):
            self.jack_client.connect(port, self.port)

    def add_handler(self, handler: MIDIInputHandler) -> None:
        """
        Add a MIDI handler to be called in the JACK process function.

        The function is idempotent: adding a handler multiple times is the same
        as adding it only once.
        """
        with self.midi_handlers_lock:
            if handler not in self.midi_handlers:
                handler.register_input(self)
                self.midi_handlers.add(handler)

    def remove_handler(self, handler: MIDIInputHandler) -> None:
        """
        Remove a MIDI handler.

        The function is idempotent: removing a missing handler does nothing.
        """
        with self.midi_handlers_lock:
            self.midi_handlers.discard(handler)

    @override
    def jack_process(self, frames: int) -> None:
        assert hasattr(self.port, "incoming_midi_events")
        messages: list[MIDIMessage] = []
        frame_time = self.jack_client.last_frame_time
        for offset, indata in self.port.incoming_midi_events():
            messages.append(MIDIMessage(frame_time + offset, bytes(indata)))
        if not self.process_when_no_messages and not messages:
            return

        with self.midi_handlers_lock:
            for handler in self.midi_handlers:
                handler.midi_process_input(messages)


class MIDIOutputHandler(abc.ABC):
    """Handler that generates outgoing  MIDI messages."""

    def __init__(self, *, name: str) -> None:
        """
        Initialize a MIDIOutputHandler.

        :param name: name to use to identify the handler
        """
        self.name = name

    def register_output(self, midi_output: "MIDIOutput") -> None:
        """Set the MIDI input when this handler is registered."""
        self.midi_output = midi_output

    @abc.abstractmethod
    def midi_process_output(self) -> None:
        """
        Generate outgoing MIDI messages.

        This runs in JACK's realtime thread.
        """


class MIDIOutput(JackHandler):
    """
    JACK handler sending MIDI output.

    Note that the MIDI output buffers on this output port are cleared at the
    start of its Jack processing: if your MIDI inputs need to enqueue output
    commands, be sure to register your MIDI output before your MIDI inputs, so
    that the output buffer is cleared *before* new commands are enqueued.
    """

    def __init__(self, name: str = "MIDI output") -> None:
        """
        Initialize a MIDI output port.

        :param name: name of the MIDI output port handled by this handler
        """
        super().__init__(name=name)

    @override
    def register(self, client: "JackClient") -> None:
        super().register(client)
        port = self.jack_client.midi_outports.register(self.name)
        assert isinstance(port, jack.OwnMidiPort)
        self.port = port
        self.midi_output_handlers: set[MIDIOutputHandler] = set()
        self.midi_output_handlers_lock = threading.Lock()

    def connect_to(self, port_name: str) -> bool:
        """
        Try to connect this output to the named port.

        :returns: True if the port was found and connected, False otherwise
        """
        input_port: jack.MidiPort | None = None
        for port in self.jack_client.get_ports(is_midi=True, is_output=False):
            if port.shortname == port_name:
                assert isinstance(port, jack.MidiPort)
                input_port = port
                break
        if input_port is None:
            return False
        self.jack_client.connect(self.port, input_port)
        return True

    def add_handler(self, handler: MIDIOutputHandler) -> None:
        """
        Add a MIDI handler to be called in the JACK process function.

        The function is idempotent: adding a handler multiple times is the same
        as adding it only once.
        """
        with self.midi_output_handlers_lock:
            if handler not in self.midi_output_handlers:
                handler.register_output(self)
                self.midi_output_handlers.add(handler)

    def remove_handler(self, handler: MIDIOutputHandler) -> None:
        """
        Remove a MIDI handler.

        The function is idempotent: removing a missing handler does nothing.
        """
        with self.midi_output_handlers_lock:
            self.midi_output_handlers.discard(handler)

    @override
    def jack_process(self, frames: int) -> None:
        self.port.clear_buffer()
        with self.midi_output_handlers_lock:
            for handler in self.midi_output_handlers:
                handler.midi_process_output()
