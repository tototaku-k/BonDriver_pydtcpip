import argparse
import asyncio
import os
import json
import time
import configparser
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse, parse_qs

from M2TS_Parser import M2TSParser
from SI.EIT_Parser import EITPacketMonitor, EITSectionMonitor, build_eit_section
from TS_Injector import TSInjector

from pydtcpip.dlna.client import DLNAClient
from pydtcpip.store import DeviceStore
from pydtcpip.client import DTCPClient
from pydtcpip.models import select_original_resource


CONTROL_HOST = "127.0.0.1"
CONTROL_PORT = 47621

TS_HOST = "127.0.0.1"
TS_PORT = 47622

ROOT = Path(__file__).resolve().parent.parent
INI_FILE = ROOT / "BonDriver_pydtcpip.ini"

DEBUG_LOG_PATH = None


def write_debug_log(message, component="pydtcpipReceiver"):
    if DEBUG_LOG_PATH is None:
        return

    timestamp = datetime.now().astimezone().isoformat(
        sep=" ",
        timespec="milliseconds",
    )
    safe_message = str(message).replace("\r", " ").replace("\n", " ")
    line = f"[{timestamp}] [Python] [{component}] {safe_message}\n".encode("utf-8")

    try:
        fd = os.open(
            str(DEBUG_LOG_PATH),
            os.O_APPEND | os.O_CREAT | os.O_WRONLY,
            0o666,
        )
        try:
            os.write(fd, line)
        finally:
            os.close(fd)
    except OSError:
        pass


def write_profile_log(event, **details):
    if DEBUG_LOG_PATH is None:
        return

    fields = " ".join(
        f"{key}={value}" for key, value in details.items()
    )
    write_debug_log(
        f"[PROFILE] {event}" + (f" {fields}" if fields else "")
    )



def load_configuration(ini_path=None):
    ini_file = (
        Path(ini_path).expanduser().resolve()
        if ini_path
        else INI_FILE
    )

    if not ini_file.is_file():
        raise FileNotFoundError(f"Configuration file not found: {ini_file}")

    config = configparser.ConfigParser(interpolation=None)

    if not config.read(ini_file, encoding="utf-8-sig"):
        raise RuntimeError(f"Failed to read configuration: {ini_file}")

    try:
        host = config.get("Connection", "Host").strip()
        dlna_port = config.getint("Connection", "DlnaPort", fallback=None)
        stream_port = config.getint("Connection", "StreamPort", fallback=None)
        quality = config.get("Quality", "Quality", fallback=None)
        if quality is not None:
            quality = quality.strip().lower()
            if quality not in ("dr", "x3", "mobile"):
                raise ValueError("Quality must be dr, x3, or mobile")
        local_control_port = config.getint("LocalServer", "ControlPort", fallback=CONTROL_PORT)
        local_ts_port = config.getint("LocalServer", "TsPort", fallback=TS_PORT)

        tuner_ids = {}
        for broadcast_type in ("GR", "BS", "CS"):
            value = config.get(
                "LiveTuner",
                broadcast_type,
                fallback=None,
            )
            tuner_ids[broadcast_type] = (
                value.strip() or None
                if value is not None
                else None
            )

    except (configparser.Error, ValueError) as error:
        raise RuntimeError(f"Invalid configuration: {error}") from error

    if (
        not host
        or any(char.isspace() for char in host)
        or any(char in host for char in "/?#@")
        or "://" in host
    ):
        raise RuntimeError("Invalid Connection.Host")

    for name, port in (
        ("DlnaPort", dlna_port),
        ("StreamPort", stream_port),
        ("LocalServer.ControlPort", local_control_port),
        ("LocalServer.TsPort", local_ts_port),
    ):
        if port is not None and not 1 <= port <= 65535:
            raise RuntimeError(f"Invalid Connection.{name}")

    if local_control_port == local_ts_port:
        raise RuntimeError("LocalServer.ControlPort and LocalServer.TsPort must be different")

    for broadcast_type, tuner_id in tuner_ids.items():
        if tuner_id is not None and (
            tuner_id.startswith("/")
            or "\\" in tuner_id
            or ".." in tuner_id.split("/")
        ):
            raise RuntimeError(f"Invalid LiveTuner.{broadcast_type}")

    return host, dlna_port, stream_port, tuner_ids, quality, local_control_port, local_ts_port



async def load_channels(host, dlna_port, tuner_ids, quality=None):
    profile_enabled = DEBUG_LOG_PATH is not None
    started = time.perf_counter() if profile_enabled else None
    results = None
    status = "completed"
    error_type = None

    try:
        results = await _load_channels_impl(
            host, dlna_port, tuner_ids, quality
        )
        return results
    except BaseException as error:
        status = "failed"
        error_type = type(error).__name__
        raise
    finally:
        if started is not None:
            details = {
                "result": status,
                "elapsed_ms": round(
                    (time.perf_counter() - started) * 1000, 2
                ),
            }

            if results is not None:
                details["services"] = len(results)

            if error_type is not None:
                details["error"] = error_type

            write_profile_log("load_channels total", **details)


async def _load_channels_impl(host, dlna_port, tuner_ids, quality=None):
    print(f"Discovering DLNA server: {host}")
    write_debug_log(f"DLNA discovery: starting host={host}")

    profile_enabled = DEBUG_LOG_PATH is not None

    async with DLNAClient() as client:
        target_host = urlparse(f"http://{host}").hostname

        try:
            discovery_started = (
                time.perf_counter() if profile_enabled else None
            )
            servers = await client.discover(timeout=3.0)

            if discovery_started is not None:
                write_profile_log(
                    "DLNA discovery (SSDP + descriptions)",
                    elapsed_ms=round(
                        (time.perf_counter() - discovery_started) * 1000, 2
                    ),
                    servers=len(servers),
                )

            print(f"Discovered DLNA servers: {len(servers)}")
            write_debug_log(f"DLNA discovery: found servers={len(servers)}")
        except Exception as error:
            print(f"DLNA discovery failed: {error}")
            write_debug_log(f"DLNA discovery: failed {type(error).__name__}: {error}")
            servers = []

        server = next(
            (
                item for item in servers
                if urlparse(item.description.location).hostname == target_host
            ),
            None,
        )

        if server is None:
            if dlna_port is None:
                raise RuntimeError(
                    f"DLNA server not found for Host={host}; "
                    "configure Connection.DlnaPort for manual connection"
                )

            url_host = f"[{host}]" if ":" in host and not host.startswith("[") else host
            server_url = f"http://{url_host}:{dlna_port}/"

            print(f"Discovery did not find the target. Trying: {server_url}")
            write_debug_log(f"DLNA connection: manual fallback url={server_url}")
            server = await client.get_server(server_url)

        print("Server:", server.description.friendly_name)
        write_debug_log(f"DLNA server: connected name={server.description.friendly_name}")

        resolved_tuner_ids = dict(tuner_ids)

        # Resolve omitted tuner IDs from the Sony LiveTuner container.
        if any(value is None for value in resolved_tuner_ids.values()):
            extension_key = "{urn:schemas-sony-com:av}videoLiveTunerContainer"
            live_root = server.description.extensions.get(extension_key)

            if not live_root:
                raise RuntimeError(
                    "DLNA device does not advertise videoLiveTunerContainer"
                )

            print(f"Discovering LiveTuner containers: {live_root}")
            write_debug_log(
                f"Channel discovery: LiveTuner root={live_root}"
            )

            live_started = time.perf_counter() if profile_enabled else None
            live_containers = await server.browse_all(live_root)

            if live_started is not None:
                write_profile_log(
                    "LiveTuner browse_all",
                    elapsed_ms=round(
                        (time.perf_counter() - live_started) * 1000, 2
                    ),
                    returned=len(live_containers),
                )

            detected_tuner_ids = {}

            suffix_to_type = {
                "DTTB": "GR",
                "BS": "BS",
                "CS": "CS",
            }

            for container in live_containers:
                container_id = container.id
                suffix = container_id.rsplit("/", 1)[-1]
                broadcast_type = suffix_to_type.get(suffix)

                if broadcast_type is None:
                    continue

                if broadcast_type in detected_tuner_ids:
                    raise RuntimeError(
                        f"Duplicate LiveTuner container: {broadcast_type}"
                    )

                detected_tuner_ids[broadcast_type] = container_id
                print(
                    f"  Detected {broadcast_type}: "
                    f"{container.title} ({container_id})"
                )

            for broadcast_type in ("GR", "BS", "CS"):
                if resolved_tuner_ids[broadcast_type] is None:
                    resolved_tuner_ids[broadcast_type] = (
                        detected_tuner_ids.get(broadcast_type)
                    )

        tuner_items = {}

        for broadcast_type in ("GR", "BS", "CS"):
            tuner_id = resolved_tuner_ids[broadcast_type]

            if not tuner_id:
                raise RuntimeError(
                    f"LiveTuner container not found: {broadcast_type}"
                )

            print(f"Browsing {broadcast_type}: {tuner_id}")
            write_debug_log(
                f"Channel discovery: browsing type={broadcast_type}"
            )

            browse_started = time.perf_counter() if profile_enabled else None
            items = await server.browse_all(tuner_id)

            if browse_started is not None:
                write_profile_log(
                    "Channel browse_all",
                    type=broadcast_type,
                    elapsed_ms=round(
                        (time.perf_counter() - browse_started) * 1000, 2
                    ),
                    returned=len(items),
                )

            tuner_items[broadcast_type] = items

            print(f"  Retrieved: {len(items)}")
            write_debug_log(
                f"Channel discovery: type={broadcast_type} "
                f"retrieved={len(items)}"
            )

    processing_started = time.perf_counter() if profile_enabled else None
    results = []
    identities = set()
    logged_resource_formats = set()

    for broadcast_type, items in tuner_items.items():
        for channel in items:
            resource_entries = []
            resource_urls = {}

            for resource in channel.resources:
                query = parse_qs(urlparse(resource.url).query)
                resource_quality = query.get("quality", [None])[0]

                resource_entries.append(
                    (resource, query, resource_quality)
                )
                resource_urls.setdefault(resource_quality, resource.url)

                if resource_quality == "dr":
                    protocol_info = resource.protocol_info.raw
                    format_key = (
                        broadcast_type,
                        resource_quality,
                        protocol_info,
                    )

                    if format_key not in logged_resource_formats:
                        logged_resource_formats.add(format_key)
                        write_debug_log(
                            f"DLNA resource format: "
                            f"type={broadcast_type} "
                            f"quality={resource_quality} "
                            f"content_type={resource.protocol_info.content_type} "
                            f"protocolInfo={protocol_info}"
                        )

            if quality is None:
                selected_resource = select_original_resource(
                    tuple(channel.resources)
                )
                if selected_resource is None:
                    raise RuntimeError(
                        f"No default DTCP resource available: {channel.channel_name}"
                    )
                selection_mode = "default"
            else:
                selected_resource = next(
                    (
                        resource
                        for resource, _, resource_quality in resource_entries
                        if resource_quality == quality
                    ),
                    None,
                )
                if selected_resource is None:
                    raise RuntimeError(
                        f"Requested resource missing "
                        f"(quality={quality}): {channel.channel_name}"
                    )
                selection_mode = quality

            if not selected_resource.protocol_info.is_dtcp:
                raise RuntimeError(
                    f"Selected resource is not DTCP: {channel.channel_name}"
                )

            selected_query = next(
                query
                for resource, query, _ in resource_entries
                if resource is selected_resource
            )

            stream_url = selected_resource.url
            selected_quality = selected_query.get(
                "quality", ["unknown"]
            )[0]

            write_debug_log(
                f"Channel identity raw: "
                f"nid={selected_query.get('nid')} "
                f"tsid={selected_query.get('tsid')} "
                f"svid={selected_query.get('svid')}"
            )

            write_debug_log(
                f"Channel resource selected: "
                f"type={broadcast_type} "
                f"channel={channel.channel_name} "
                f"mode={selection_mode} "
                f"quality={selected_quality}"
            )

            identity = {
                "nid": selected_query.get("nid", [""])[0].lower(),
                "tsid": selected_query.get("tsid", [""])[0].lower(),
                "sid": selected_query.get("svid", [""])[0].lower(),
            }

            if not all(identity.values()):
                raise RuntimeError(
                    f"Invalid identity: {channel.channel_name}"
                )

            try:
                numeric_identity = {
                    name: int(value, 16)
                    for name, value in identity.items()
                }
            except ValueError as error:
                raise RuntimeError(
                    f"Invalid hexadecimal identity: "
                    f"{channel.channel_name}"
                ) from error

            key = (
                numeric_identity["nid"],
                numeric_identity["tsid"],
                numeric_identity["sid"],
            )

            if key in identities:
                raise RuntimeError(f"Duplicate identity: {key}")

            identities.add(key)

            results.append({
                "index": len(results),
                "broadcast_type": broadcast_type,
                "name": channel.channel_name,
                "channel_number": channel.channel_number,
                "nid": identity["nid"],
                "tsid": identity["tsid"],
                "sid": identity["sid"],
                "resources": {
                    "dr": resource_urls.get("dr"),
                    "x3": resource_urls.get("x3"),
                    "mobile": resource_urls.get("mobile"),
                },
                "stream_url": stream_url,
                "object_id": channel.id,
                "dlna_location": server.description.location,
                "program": {
                    "title": getattr(channel, "title", None),
                    "scheduled_start_time": getattr(
                        channel, "scheduled_start_time", None
                    ),
                    "scheduled_end_time": getattr(
                        channel, "scheduled_end_time", None
                    ),
                    "description": getattr(channel, "description", None),
                    "long_description": getattr(
                        channel, "long_description", None
                    ),
                },
            })
    if processing_started is not None:
        write_profile_log(
            "Channel processing",
            elapsed_ms=round(
                (time.perf_counter() - processing_started) * 1000, 2
            ),
            services=len(results),
        )


    print("Retrieved services:", len(results))
    write_debug_log(f"Channel discovery: total services={len(results)}")

    for broadcast_type in tuner_items:
        count = sum(
            1 for channel in results
            if channel["broadcast_type"] == broadcast_type
        )
        print(f"  {broadcast_type}: {count}")


    return results


class ReceiverServer:
    def __init__(self, channels, credentials, srm):
        self.channels = channels
        self.credentials = credentials
        self.srm = srm

        self.ts_writer = None
        self.stream_task = None
        self.current_channel = None
        self.last_error = None
        self.client_writers = set()
        self.shutting_down = False
        self.shutdown_event = asyncio.Event()

        self.dlna_location = (
            channels[0].get("dlna_location") if channels else None
        )
        self.dlna_client = None
        self.dlna_server = None
        self.program_refresh_task = None
        self.program_refresh_interval = 60
        self.ts_injector = None

    async def open_dlna(self):
        profile_enabled = DEBUG_LOG_PATH is not None
        started = time.perf_counter() if profile_enabled else None

        if not self.dlna_location:
            write_debug_log("Program refresh: DLNA location unavailable")
            if started is not None:
                write_profile_log(
                    "Program DLNA session",
                    result="unavailable",
                    elapsed_ms=round(
                        (time.perf_counter() - started) * 1000, 2
                    ),
                )
            return False

        client = DLNAClient(timeout=10.0)

        try:
            await client.__aenter__()
            server = await client.get_server(self.dlna_location)
        except Exception as error:
            try:
                await client.close()
            except Exception:
                pass

            write_debug_log(
                f"Program refresh: DLNA connection failed "
                f"{type(error).__name__}: {error}"
            )
            if started is not None:
                write_profile_log(
                    "Program DLNA session",
                    result="failed",
                    error=type(error).__name__,
                    elapsed_ms=round(
                        (time.perf_counter() - started) * 1000, 2
                    ),
                )
            print(
                "[DLNA PROGRAM INFO WARNING]",
                type(error).__name__,
                str(error),
            )
            return False

        self.dlna_client = client
        self.dlna_server = server

        write_debug_log(
            f"Program refresh: DLNA session opened "
            f"server={server.description.friendly_name}"
        )
        if started is not None:
            write_profile_log(
                "Program DLNA session",
                result="success",
                elapsed_ms=round(
                    (time.perf_counter() - started) * 1000, 2
                ),
            )
        return True

    async def close_dlna(self):
        client = self.dlna_client
        self.dlna_client = None
        self.dlna_server = None

        if client is not None:
            try:
                await client.close()
                write_debug_log("Program refresh: DLNA session closed")
            except Exception as error:
                write_debug_log(
                    f"Program refresh: DLNA close failed "
                    f"{type(error).__name__}: {error}"
                )

    async def stop_program_refresh(self):
        task = self.program_refresh_task
        self.program_refresh_task = None

        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception as error:
                write_debug_log(
                    f"Program refresh stop error: "
                    f"{type(error).__name__}: {error}"
                )

    async def refresh_program_loop(self, channel):
        channel_name = channel["name"]
        object_id = channel.get("object_id")

        if not object_id:
            write_debug_log(
                f"Program refresh: object ID missing channel={channel_name}"
            )
            return

        while (
            self.current_channel is channel
            and not self.shutting_down
        ):
            try:
                if self.dlna_server is None:
                    raise RuntimeError("DLNA server is not connected")

                result = await self.dlna_server.browse_metadata(object_id)
                objects = result.objects

                if not objects:
                    write_debug_log(
                        f"Program refresh: no metadata returned "
                        f"channel={channel_name}"
                    )
                else:
                    item = objects[0]

                    program = {
                        "title": getattr(item, "title", None),
                        "scheduled_start_time": getattr(
                            item, "scheduled_start_time", None
                        ),
                        "scheduled_end_time": getattr(
                            item, "scheduled_end_time", None
                        ),
                        "description": getattr(item, "description", None),
                        "long_description": getattr(
                            item, "long_description", None
                        ),
                    }

                    channel["program"] = program

                    if self.ts_injector is not None:
                        try:
                            eit_channel = dict(channel)
                            for key in ("nid", "tsid", "sid"):
                                eit_channel[key] = int(
                                    channel[key],
                                    16,
                                )

                            for field_name, field_value in program.items():
                                if not isinstance(field_value, str):
                                    continue

                                for position, char in enumerate(field_value):
                                    codepoint = ord(char)

                                    is_private_use = (
                                        0xE000 <= codepoint <= 0xF8FF
                                        or 0xF0000 <= codepoint <= 0xFFFFD
                                        or 0x100000 <= codepoint <= 0x10FFFD
                                    )

                                    if is_private_use:
                                        start = max(0, position - 8)
                                        end = min(len(field_value), position + 9)
                                        context = field_value[start:end]

                                        write_debug_log(
                                            f"EIT private-use character: "
                                            f"field={field_name} "
                                            f"index={position} "
                                            f"codepoint=U+{codepoint:04X} "
                                            f"context={context!r}"
                                        )

                            section = build_eit_section(
                                eit_channel,
                                program,
                            )
                            self.ts_injector.set_section(section)
                            write_debug_log(
                                f"EIT section generated: "
                                f"channel={channel_name} "
                                f"bytes={len(section)}",
                                component="EIT_Parser",
                            )
                        except Exception as error:
                            write_debug_log(
                                f"EIT generation failed: "
                                f"channel={channel_name} "
                                f"{type(error).__name__}: {error}",
                                component="EIT_Parser",
                            )

                    write_debug_log(
                        f"Program refresh: updated channel={channel_name} "
                        f"title={program['title']!r} "
                        f"start={program['scheduled_start_time']} "
                        f"end={program['scheduled_end_time']}"
                    )

            except asyncio.CancelledError:
                raise

            except Exception as error:
                write_debug_log(
                    f"Program refresh: failed channel={channel_name} "
                    f"{type(error).__name__}: {error}"
                )

            await asyncio.sleep(self.program_refresh_interval)

    async def start_program_refresh(self, channel):
        await self.stop_program_refresh()

        if self.dlna_server is None:
            write_debug_log(
                f"Program refresh: skipped; DLNA unavailable "
                f"channel={channel['name']}"
            )
            return

        self.program_refresh_task = asyncio.create_task(
            self.refresh_program_loop(channel)
        )

    async def shutdown(self):
        if self.shutting_down:
            return

        self.shutting_down = True
        print("Shutting down receiver...")

        await self.stop_stream()
        await self.close_dlna()

        writers = list(self.client_writers)

        for writer in writers:
            if not writer.is_closing():
                writer.close()

        if writers:
            await asyncio.gather(
                *(writer.wait_closed() for writer in writers),
                return_exceptions=True,
            )

        self.client_writers.clear()

        print("Receiver shutdown complete.")

    async def stop_stream(self):
        await self.stop_program_refresh()

        task = self.stream_task
        channel = self.current_channel
        self.stream_task = None
        self.current_channel = None

        if task is not None:
            channel_name = channel["name"] if channel else "unknown"
            write_debug_log(f"Stream: stopping channel={channel_name}")
            task.cancel()

            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception as error:
                print("[STREAM STOP ERROR]", repr(error))
                write_debug_log(
                    f"Stream stop error: {type(error).__name__}: {error}"
                )

            write_debug_log(f"Stream: stopped channel={channel_name}")

        self.ts_injector = None
        print("Stream stopped.")

    async def stream_channel(self, channel):
        parser = M2TSParser()
        eit_monitor = EITPacketMonitor()
        injected_eit_monitor = EITPacketMonitor()
        eit_section_monitor = EITSectionMonitor()
        writer = self.ts_writer

        print(
            f"Starting stream: [{channel['index']}] "
            f"{channel['name']}"
        )
        write_debug_log(
            f"Stream: starting index={channel['index']} name={channel['name']}"
        )

        self.last_error = None
        self.client_writers = set()
        self.shutting_down = False

        try:
            async with DTCPClient(
                self.credentials,
                srm=self.srm,
            ) as dtcp:

                async def on_data(data):
                    if writer.is_closing():
                        raise ConnectionError("TS client disconnected")

                    ts_data = parser.feed(data)

                    if ts_data:
                        eit_monitor.feed(ts_data)
                        if self.ts_injector is not None:
                            ts_data = self.ts_injector.feed(ts_data)

                        injected_eit_monitor.feed(ts_data)
                        eit_section_monitor.feed(ts_data)

                        writer.write(ts_data)
                        await writer.drain()

                received = await dtcp.stream(
                    channel["stream_url"],
                    on_data,
                )

                print("Stream ended. DTCP bytes:", received)
                write_debug_log(
                    f"Stream: ended channel={channel['name']} dtcp_bytes={received}"
                )

        except asyncio.CancelledError:
            write_debug_log(f"Stream: cancelled channel={channel['name']}")
            raise

        except Exception as error:
            self.last_error = str(error)
            print("[STREAM ERROR]", type(error).__name__, str(error))
            write_debug_log(
                f"Stream error: channel={channel['name']} "
                f"{type(error).__name__}: {error}"
            )

        finally:
            write_debug_log(
                f"Stream statistics: channel={channel['name']} "
                f"TS packets={parser.total_packets} "
                f"TS bytes={parser.total_packets * 188}"
            )

            write_debug_log(
                f"EIT diagnostic: channel={channel['name']} "
                f"monitored_packets={eit_monitor.total_packets} "
                f"eit_pid_0x0012_packets={eit_monitor.eit_packets} "
                f"pid_counts={eit_monitor.pid_counts} "
                f"all_pid_counts={eit_monitor.all_pid_counts} "
                f"tei_packets={eit_monitor.transport_error_packets} "
                f"invalid_sync_packets={eit_monitor.invalid_sync_packets} "
                f"trailing_bytes={eit_monitor.trailing_bytes}",
                component="EIT_Parser",
            )

            write_debug_log(
                f"Post-injection EIT diagnostic: channel={channel['name']} "
                f"monitored_packets={injected_eit_monitor.total_packets} "
                f"eit_pid_0x0012_packets={injected_eit_monitor.eit_packets} "
                f"pid_counts={injected_eit_monitor.pid_counts} "
                f"tei_packets={injected_eit_monitor.transport_error_packets} "
                f"invalid_sync_packets={injected_eit_monitor.invalid_sync_packets} "
                f"trailing_bytes={injected_eit_monitor.trailing_bytes}",
                component="EIT_Parser",
            )

            eit_section_monitor.finish()

            write_debug_log(
                f"EIT section validation: channel={channel['name']} "
                f"eit_packets={eit_section_monitor.eit_packets} "
                f"completed_sections={eit_section_monitor.completed_sections} "
                f"crc_valid={eit_section_monitor.crc_valid_sections} "
                f"crc_invalid={eit_section_monitor.crc_invalid_sections} "
                f"continuity_errors={eit_section_monitor.continuity_errors} "
                f"section_length_errors={eit_section_monitor.section_length_errors} "
                f"tei_packets={eit_section_monitor.transport_error_packets} "
                f"invalid_sync_packets={eit_section_monitor.invalid_sync_packets} "
                f"invalid_header_packets={eit_section_monitor.invalid_header_packets} "
                f"incomplete_sections={eit_section_monitor.incomplete_sections} "
                f"trailing_bytes={eit_section_monitor.trailing_bytes}",
                component="EIT_Parser",
            )

            if self.stream_task is asyncio.current_task():
                self.stream_task = None
                self.current_channel = None
                self.ts_injector = None
                refresh_task = self.program_refresh_task
                self.program_refresh_task = None
                if refresh_task is not None:
                    refresh_task.cancel()

    async def select_channel(self, index):
        if self.ts_writer is None or self.ts_writer.is_closing():
            write_debug_log(f"Channel selection failed: index={index} reason=TS client not connected")
            return {
                "ok": False,
                "error": "TS client is not connected",
            }

        if not isinstance(index, int) or not (0 <= index < len(self.channels)):
            write_debug_log(f"Channel selection failed: invalid index={index}")
            return {
                "ok": False,
                "error": "Invalid channel index",
            }

        await self.stop_stream()

        channel = self.channels[index]
        self.ts_injector = TSInjector(
            debug_logger=lambda message: write_debug_log(
                message,
                component="TS_Injector",
            )
        )
        self.current_channel = channel

        self.stream_task = asyncio.create_task(
            self.stream_channel(channel)
        )
        await self.start_program_refresh(channel)
        write_debug_log(f"Channel selected: index={channel['index']} name={channel['name']}")

        return {
            "ok": True,
            "command": "SELECT",
            "index": channel["index"],
            "name": channel["name"],
            "nid": channel["nid"],
            "tsid": channel["tsid"],
            "sid": channel["sid"],
        }

    async def handle_control(self, reader, writer):
        peer = writer.get_extra_info("peername")
        self.client_writers.add(writer)
        print("Control client connected:", peer)

        try:
            while True:
                line = await reader.readline()

                if not line:
                    break

                command = None

                try:
                    request = json.loads(line.decode("utf-8-sig"))
                    command = (
                        request.get("command")
                        if isinstance(request, dict)
                        else None
                    )

                    if command == "PING":
                        response = {
                            "ok": True,
                            "server": "pydtcpipReceiver",
                            "services": len(self.channels),
                        }

                    elif command == "GET_CHANNELS":
                        response = {
                            "ok": True,
                            "count": len(self.channels),
                            "channels": [
                                {
                                    "index": ch["index"],
        "broadcast_type": ch["broadcast_type"],
                                    "name": ch["name"],
                                    "channel_number": ch["channel_number"],
                                    "nid": ch["nid"],
                                    "tsid": ch["tsid"],
                                    "sid": ch["sid"],
                                }
                                for ch in self.channels
                            ],
                        }

                    elif command == "GET_CURRENT_PROGRAM":
                        channel = self.current_channel

                        if channel is None:
                            response = {
                                "ok": True,
                                "available": False,
                                "channel": None,
                                "program": None,
                            }
                        else:
                            program = channel.get("program") or {}
                            has_program_info = any(
                                value not in (None, "", "-")
                                for value in program.values()
                            )

                            response = {
                                "ok": True,
                                "available": has_program_info,
                                "channel": {
                                    "index": channel["index"],
                                    "broadcast_type": channel["broadcast_type"],
                                    "name": channel["name"],
                                },
                                "program": (
                                    program if has_program_info else None
                                ),
                            }

                    elif command == "SELECT":
                        response = await self.select_channel(
                            request.get("index")
                        )

                    elif command == "STOP":
                        write_debug_log("Control command: STOP")
                        await self.stop_stream()
                        response = {"ok": True, "command": "STOP"}

                    elif command == "STATUS":
                        response = {
                            "ok": True,
                            "streaming": (
                                self.stream_task is not None
                                and not self.stream_task.done()
                            ),
                            "channel": (
                                self.current_channel["name"]
                                if self.current_channel else None
                            ),
                            "error": self.last_error,
                        }

                    elif command == "SHUTDOWN":
                        requested_pid = request.get("pid")

                        if (
                            isinstance(requested_pid, int)
                            and not isinstance(requested_pid, bool)
                            and requested_pid == os.getpid()
                        ):
                            response = {
                                "ok": True,
                                "command": "SHUTDOWN",
                            }
                        else:
                            response = {
                                "ok": False,
                                "error": "PID mismatch",
                            }
                    else:
                        response = {
                            "ok": False,
                            "error": "Unknown command",
                        }

                except (json.JSONDecodeError, UnicodeDecodeError):
                    response = {
                        "ok": False,
                        "error": "Invalid JSON",
                    }

                except Exception as error:
                    write_debug_log(
                        f"Control command error: "
                        f"{type(error).__name__}: {error}"
                    )
                    response = {
                        "ok": False,
                        "error": "Internal server error",
                    }

                payload = (
                    json.dumps(response, ensure_ascii=False) + "\n"
                ).encode("utf-8")

                writer.write(payload)
                await writer.drain()

                if command == "SHUTDOWN" and response.get("ok"):
                    self.shutdown_event.set()
                    break

        except (ConnectionError, asyncio.CancelledError):
            pass

        finally:
            self.client_writers.discard(writer)
            writer.close()

            try:
                await writer.wait_closed()
            except (ConnectionError, asyncio.CancelledError):
                pass

            print("Control client disconnected:", peer)

    async def handle_ts_client(self, reader, writer):
        peer = writer.get_extra_info("peername")

        if self.ts_writer is not None:
            print("Rejecting additional TS client:", peer)
            write_debug_log(f"TS client rejected: peer={peer} reason=already connected")
            writer.close()
            await writer.wait_closed()
            return

        self.client_writers.add(writer)
        self.ts_writer = writer
        print("TS client connected:", peer)
        write_debug_log(f"TS client connected: peer={peer}")

        try:
            # Keep the connection alive until the client disconnects.
            while await reader.read(4096):
                pass

        except (ConnectionError, asyncio.CancelledError):
            pass

        finally:
            if self.ts_writer is writer:
                self.ts_writer = None
                if not self.shutting_down:
                    await self.stop_stream()

            self.client_writers.discard(writer)
            writer.close()

            try:
                await writer.wait_closed()
            except ConnectionError:
                pass

            print("TS client disconnected:", peer)
            write_debug_log(f"TS client disconnected: peer={peer}")


async def main(ini_path=None):
    profile_enabled = DEBUG_LOG_PATH is not None
    main_started = time.perf_counter() if profile_enabled else None

    stage_started = time.perf_counter() if profile_enabled else None
    host, dlna_port, stream_port, tuner_ids, quality, local_control_port, local_ts_port = load_configuration(ini_path)

    if stage_started is not None:
        write_profile_log(
            "Configuration",
            elapsed_ms=round(
                (time.perf_counter() - stage_started) * 1000, 2
            ),
        )
    print(f"Target host: {host}")
    write_debug_log(
        f"Configuration loaded: host={host} "
        f"control_port={local_control_port} ts_port={local_ts_port}"
    )
    print(f"DLNA port fallback: {dlna_port}")
    print(f"Stream port setting: {stream_port}")

    channels = await load_channels(host, dlna_port, tuner_ids, quality)

    if main_started is not None:
        write_profile_log(
            "Channels ready",
            elapsed_ms=round(
                (time.perf_counter() - main_started) * 1000, 2
            ),
            services=len(channels),
        )

    print("Loading DTCP-IP credentials...")
    write_debug_log("DTCP-IP credentials: loading")

    credentials_started = time.perf_counter() if profile_enabled else None
    store = DeviceStore()
    credentials = store.load_credentials()
    srm = store.load_srm()

    if credentials_started is not None:
        write_profile_log(
            "Credentials and SRM loading",
            elapsed_ms=round(
                (time.perf_counter() - credentials_started) * 1000, 2
            ),
        )

    if credentials is None:
        write_debug_log("DTCP-IP credentials: not found")
        raise RuntimeError("DTCP-IP credentials not found")

    print("DTCP-IP credentials loaded.")
    print("SRM loaded.")
    write_debug_log("DTCP-IP credentials and SRM: loaded")

    receiver_started = time.perf_counter() if profile_enabled else None
    receiver = ReceiverServer(channels, credentials, srm)
    await receiver.open_dlna()

    if receiver_started is not None:
        write_profile_log(
            "Receiver initialization",
            elapsed_ms=round(
                (time.perf_counter() - receiver_started) * 1000, 2
            ),
        )

    control_started = time.perf_counter() if profile_enabled else None
    control_server = await asyncio.start_server(
        receiver.handle_control,
        CONTROL_HOST,
        local_control_port,
        limit=1024 * 1024,
    )

    write_debug_log(
        f"Control server: listening on {CONTROL_HOST}:{local_control_port}"
    )

    if control_started is not None:
        write_profile_log(
            "Control server startup",
            elapsed_ms=round(
                (time.perf_counter() - control_started) * 1000, 2
            ),
        )

    ts_started = time.perf_counter() if profile_enabled else None
    ts_server = await asyncio.start_server(
        receiver.handle_ts_client,
        TS_HOST,
        local_ts_port,
    )

    write_debug_log(
        f"TS server: listening on {TS_HOST}:{local_ts_port}"
    )

    if ts_started is not None:
        write_profile_log(
            "TS server startup",
            elapsed_ms=round(
                (time.perf_counter() - ts_started) * 1000, 2
            ),
        )

    if main_started is not None:
        write_profile_log(
            "Receiver startup total",
            elapsed_ms=round(
                (time.perf_counter() - main_started) * 1000, 2
            ),
        )

    print()
    print("===== PYDTCPIP RECEIVER =====")
    print(f"Control: {CONTROL_HOST}:{local_control_port}")
    print(f"TS data: {TS_HOST}:{local_ts_port}")
    print("Commands: PING, GET_CHANNELS, SELECT, STOP, STATUS")
    print("Press Ctrl+C to stop.")

    try:
        async with control_server, ts_server:
            await receiver.shutdown_event.wait()
    finally:
        write_debug_log("Receiver: shutting down servers")
        control_server.close()
        ts_server.close()

        await asyncio.gather(
            control_server.wait_closed(),
            ts_server.wait_closed(),
        )

        await receiver.shutdown()
        write_debug_log("Receiver: shutdown completed")

if __name__ == "__main__":
    try:
        parser = argparse.ArgumentParser()
        parser.add_argument("--ini", dest="ini_path", type=Path)
        parser.add_argument("--debug-log", dest="debug_log_path", type=Path)
        args = parser.parse_args()

        if args.debug_log_path is not None:
            DEBUG_LOG_PATH = args.debug_log_path.expanduser().resolve()
            write_debug_log("Receiver: starting")

        asyncio.run(main(args.ini_path))
        write_debug_log("Receiver: process completed")
    except KeyboardInterrupt:
        print("\nReceiver stopped.")
        write_debug_log("Receiver: stopped by KeyboardInterrupt")
    except Exception as error:
        print("[ERROR]", type(error).__name__, str(error))
        write_debug_log(f"Receiver: unhandled error {type(error).__name__}: {error}")
        raise
