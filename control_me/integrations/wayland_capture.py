#!/usr/bin/env python3
"""Capture one GNOME Wayland frame through Mutter ScreenCast and PipeWire.

The helper runs under the system Python so it can use distribution-provided
PyGObject and GStreamer bindings without adding them to the application's venv.
It writes a binary frame header and RGB pixels to stdout; errors go to stderr.
The capture approach follows the Mutter ScreenCast technique used by Snapclip:
https://github.com/gitoffmylibrary/snapclip
"""

import struct
import sys

import gi

gi.require_version("Gst", "1.0")
from gi.repository import Gio, GLib, Gst


_BUS_NAME = "org.gnome.Mutter.ScreenCast"
_DISPLAY_CONFIG_NAME = "org.gnome.Mutter.DisplayConfig"
_FRAME_TIMEOUT_NS = 10 * Gst.SECOND
_FRAME_HEADER = struct.Struct("!III")


class MutterWaylandCapture:
    def _primary_monitor(self, bus):
        state = bus.call_sync(
            _DISPLAY_CONFIG_NAME,
            "/org/gnome/Mutter/DisplayConfig",
            _DISPLAY_CONFIG_NAME,
            "GetCurrentState",
            None,
            None,
            Gio.DBusCallFlags.NONE,
            5000,
            None,
        )
        _serial, monitors, logical_monitors, properties = state.unpack()
        modes_by_connector = {}
        for spec, modes, _monitor_properties in monitors:
            current_mode = next(
                (mode for mode in modes if mode[6].get("is-current")),
                None,
            )
            if current_mode:
                modes_by_connector[spec[0]] = (int(current_mode[1]), int(current_mode[2]))

        primary = next((monitor for monitor in logical_monitors if monitor[4]), None)
        if primary is None:
            raise RuntimeError("Mutter did not report a primary monitor.")

        x, y, scale, transform = int(primary[0]), int(primary[1]), float(primary[2]), int(primary[3])
        outputs = primary[5]
        if not outputs:
            raise RuntimeError("Mutter's primary monitor has no active output.")
        connector = outputs[0][0]
        mode_size = modes_by_connector.get(connector)
        if not mode_size:
            raise RuntimeError("Mutter did not report the primary monitor's current mode.")

        width, height = mode_size
        if transform & 1:
            width, height = height, width
        if properties.get("layout-mode", 1) == 1 and scale > 0:
            width = int(round(width / scale))
            height = int(round(height / scale))
        if width <= 0 or height <= 0:
            raise RuntimeError("Mutter reported invalid primary monitor dimensions.")
        return connector, (x, y, width, height)


    def _record_area(self, bus, session, connector, rectangle):
        properties = {"cursor-mode": GLib.Variant("u", 0)}
        try:
            result = bus.call_sync(
                _BUS_NAME,
                session,
                f"{_BUS_NAME}.Session",
                "RecordArea",
                GLib.Variant("(iiiia{sv})", (*rectangle, properties)),
                None,
                Gio.DBusCallFlags.NONE,
                5000,
                None,
            )
        except GLib.Error:
            result = bus.call_sync(
                _BUS_NAME,
                session,
                f"{_BUS_NAME}.Session",
                "RecordMonitor",
                GLib.Variant("(sa{sv})", (connector, properties)),
                None,
                Gio.DBusCallFlags.NONE,
                5000,
                None,
            )
        return result.unpack()[0]


    def _pipewire_node(self, bus, session, stream):
        state = {}
        loop = GLib.MainLoop()

        def on_stream_added(_connection, _sender, _path, _interface, _signal, parameters):
            state["node"] = parameters.unpack()[0]
            loop.quit()

        def on_timeout():
            state["timed_out"] = True
            loop.quit()
            return GLib.SOURCE_REMOVE

        subscription = bus.signal_subscribe(
            _BUS_NAME,
            f"{_BUS_NAME}.Stream",
            "PipeWireStreamAdded",
            stream,
            None,
            Gio.DBusSignalFlags.NONE,
            on_stream_added,
        )
        timeout_id = GLib.timeout_add_seconds(10, on_timeout)
        try:
            bus.call_sync(
                _BUS_NAME,
                session,
                f"{_BUS_NAME}.Session",
                "Start",
                None,
                None,
                Gio.DBusCallFlags.NONE,
                5000,
                None,
            )
            loop.run()
        finally:
            bus.signal_unsubscribe(subscription)
            if not state.get("timed_out"):
                GLib.source_remove(timeout_id)

        if "node" not in state:
            raise RuntimeError("Mutter did not provide a PipeWire stream.")
        return int(state["node"])


    def _read_frame(self, node):
        pipeline = Gst.parse_launch(
            f"pipewiresrc path={node} num-buffers=1 ! videoconvert ! "
            "video/x-raw,format=RGB ! appsink name=frame max-buffers=1 "
            "drop=false sync=false"
        )
        try:
            sink = pipeline.get_by_name("frame")
            if sink is None or pipeline.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
                raise RuntimeError("GStreamer could not start the PipeWire capture.")
            sample = sink.emit("try-pull-sample", _FRAME_TIMEOUT_NS)
            if sample is None:
                raise RuntimeError("PipeWire did not deliver a screen frame.")

            caps = sample.get_caps().get_structure(0)
            width = int(caps.get_value("width"))
            height = int(caps.get_value("height"))
            buffer = sample.get_buffer()
            success, mapped = buffer.map(Gst.MapFlags.READ)
            if not success:
                raise RuntimeError("Could not read the PipeWire screen frame.")
            try:
                pixels = bytes(mapped.data)
            finally:
                buffer.unmap(mapped)

            if height <= 0 or len(pixels) % height:
                raise RuntimeError("GStreamer returned an invalid screen frame layout.")
            stride = len(pixels) // height
            if width <= 0 or height <= 0 or stride < width * 3:
                raise RuntimeError("GStreamer returned invalid screen frame dimensions.")
            if len(pixels) < stride * (height - 1) + width * 3:
                raise RuntimeError("GStreamer returned a truncated screen frame.")
            return width, height, stride, pixels
        finally:
            pipeline.set_state(Gst.State.NULL)


    def capture(self):
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        connector, rectangle = self._primary_monitor(bus)
        result = bus.call_sync(
            _BUS_NAME,
            f"/{_BUS_NAME.replace('.', '/')}",
            _BUS_NAME,
            "CreateSession",
            GLib.Variant("(a{sv})", ({},)),
            None,
            Gio.DBusCallFlags.NONE,
            5000,
            None,
        )
        session = result.unpack()[0]
        try:
            stream = self._record_area(bus, session, connector, rectangle)
            node = self._pipewire_node(bus, session, stream)
            return self._read_frame(node)
        finally:
            try:
                bus.call_sync(
                    _BUS_NAME,
                    session,
                    f"{_BUS_NAME}.Session",
                    "Stop",
                    None,
                    None,
                    Gio.DBusCallFlags.NONE,
                    2000,
                    None,
                )
            except GLib.Error:
                pass


    def main(self):
        try:
            Gst.init(None)
            width, height, stride, pixels = self.capture()
            sys.stdout.buffer.write(_FRAME_HEADER.pack(width, height, stride))
            sys.stdout.buffer.write(pixels)
            sys.stdout.buffer.flush()
        except (GLib.Error, RuntimeError, ValueError, TypeError) as exc:
            print(f"Flash-free GNOME capture failed: {exc}", file=sys.stderr)
            return 1
        return 0


if __name__ == "__main__":
    raise SystemExit(MutterWaylandCapture().main())
