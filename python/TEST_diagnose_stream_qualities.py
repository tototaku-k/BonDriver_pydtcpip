import argparse
import asyncio
import sys
from pathlib import Path

from pydtcpip.client import DTCPClient
from pydtcpip.store import DeviceStore

from M2TS_Parser import M2TSParser
from PSI_Parser import PSISectionAnalyzer

from pydtcpipReceiver import (
    load_configuration,
    load_channels,
)

from SI.EIT_Parser import EITPacketMonitor


TARGET = {
    "broadcast_type": "GR",
    "nid": "7fe0",
    "tsid": "7fe0",
    "sid": "400",
}

QUALITIES = ("dr", "x3", "mobile")


async def test_quality(credentials, srm, channel, quality, seconds):
    url = channel["resources"].get(quality)

    if not url:
        print(f"\n[{quality}] Resource unavailable")
        return

    parser = M2TSParser()
    monitor = EITPacketMonitor()
    psi = PSISectionAnalyzer()
    clear_bytes = 0
    timed_out = False
    received = None
    error_type = None

    async def on_data(data):
        nonlocal clear_bytes

        clear_bytes += len(data)
        ts_data = parser.feed(data)

        if ts_data:
            monitor.feed(ts_data)
            psi.feed(ts_data)

    print(f"\n--- quality={quality} ---")
    print(f"Capture duration: {seconds} seconds")

    try:
        async with DTCPClient(credentials, srm=srm) as dtcp:
            try:
                async with asyncio.timeout(seconds):
                    received = await dtcp.stream(url, on_data)
            except TimeoutError:
                timed_out = True

    except asyncio.CancelledError:
        raise
    except Exception as error:
        error_type = type(error).__name__

    print("Result:", "TIME LIMIT" if timed_out else (
        "ERROR" if error_type else "COMPLETED"
    ))

    if error_type:
        print("Error type:", error_type)

    if received is not None:
        print("DTCP stream returned bytes:", received)

    print("Decrypted input bytes:", clear_bytes)
    print("M2TS packets:", parser.total_packets)
    print("TS output bytes:", parser.total_packets * 188)
    print("Parser remaining bytes:", len(parser.buffer))
    print("TS packets monitored:", monitor.total_packets)
    print("Invalid sync packets:", monitor.invalid_sync_packets)
    print("Transport error packets:", monitor.transport_error_packets)

    print("\nPSI/SI PID counts:")
    for pid, name in monitor.MONITORED_PIDS.items():
        print(
            f"  {name:8s} PID=0x{pid:04X}: "
            f"{monitor.pid_counts[pid]}"
        )

    print("\nTop 20 PIDs:")
    for pid, count in sorted(
        monitor.all_pid_counts.items(),
        key=lambda item: item[1],
        reverse=True,
    )[:20]:
        print(f"  PID=0x{pid:04X} ({pid:5d}): {count}")

    print("\nEIT packets:", monitor.eit_packets)
    print("Trailing TS bytes:", monitor.trailing_bytes)
    psi.report()


async def main(seconds):
    root = Path(__file__).resolve().parent.parent
    ini_path = root / "BonDriver_pydtcpip.ini"

    print("Loading configuration...")

    host, dlna_port, stream_port, tuner_ids, _, _, _ = (
        load_configuration(ini_path)
    )

    print("Discovering DLNA services...")
    channels = await load_channels(host, dlna_port, tuner_ids)

    channel = next(
        (
            item for item in channels
            if item["broadcast_type"] == TARGET["broadcast_type"]
            and item["nid"] == TARGET["nid"]
            and item["tsid"] == TARGET["tsid"]
            and item["sid"] == TARGET["sid"]
        ),
        None,
    )

    if channel is None:
        raise RuntimeError("Target GR service was not found")

    print("\nTarget service:", channel["name"])
    print("Channel number:", channel["channel_number"])
    print("Loading DTCP-IP credentials...")

    store = DeviceStore()
    credentials = store.load_credentials()
    srm = store.load_srm()

    if credentials is None:
        raise RuntimeError("DTCP-IP credentials unavailable")

    print("Credentials loaded.")
    print("SRM:", "loaded" if srm is not None else "not available")

    for quality in QUALITIES:
        await test_quality(
            credentials,
            srm,
            channel,
            quality,
            seconds,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--seconds",
        type=float,
        default=10.0,
        help="Capture duration per quality (default: 10 seconds)",
    )
    args = parser.parse_args()

    if not 1 <= args.seconds <= 60:
        parser.error("--seconds must be between 1 and 60")

    try:
        asyncio.run(main(args.seconds))
    except KeyboardInterrupt:
        print("\nDiagnostic interrupted.")
        sys.exit(130)
    except Exception as error:
        print(
            "\n[DIAGNOSTIC ERROR]",
            type(error).__name__,
        )
        sys.exit(1)
