import asyncio
import pprint
from urllib.parse import urlparse

from pydtcpip.dlna.client import DLNAClient
from pydtcpipReceiver import load_configuration


EXTENSION_KEY = "{urn:schemas-sony-com:av}videoLiveTunerContainer"

CANDIDATE_FIELDS = (
    "title",
    "channel_name",
    "channel_number",
    "scheduled_start_time",
    "scheduled_end_time",
    "start_time",
    "end_time",
    "date",
    "description",
    "long_description",
    "genre",
    "program",
    "program_info",
)


def get_fields(obj):
    if hasattr(obj, "model_dump"):
        try:
            return obj.model_dump(mode="python")
        except Exception:
            pass

    if hasattr(obj, "__dict__"):
        return vars(obj)

    return {}


def print_channel(broadcast_type, channel, index):
    fields = get_fields(channel)

    print()
    print("=" * 72)
    print(f"{broadcast_type} / Item {index}")
    print("Class:", type(channel).__module__ + "." + type(channel).__name__)
    print("Field names:", list(fields.keys()))

    print("--- Candidate attributes ---")

    for name in CANDIDATE_FIELDS:
        try:
            value = getattr(channel, name)
        except Exception:
            continue

        print(f"{name}: {value!r} [{type(value).__name__}]")

    print("--- Non-resource fields ---")

    display_fields = {
        key: value
        for key, value in fields.items()
        if key != "resources"
    }

    pprint.pp(display_fields, width=120, sort_dicts=False)


async def main():
    (
        host,
        dlna_port,
        stream_port,
        tuner_ids,
        quality,
        local_control_port,
        local_ts_port,
    ) = load_configuration()

    print("Target:", host)

    async with DLNAClient() as client:
        target_host = urlparse(f"http://{host}").hostname

        try:
            servers = await client.discover(timeout=3.0)
        except Exception as error:
            print("Discovery error:", repr(error))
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
                raise RuntimeError("nasne not found and DlnaPort is not configured")

            url_host = (
                f"[{host}]" if ":" in host and not host.startswith("[") else host
            )
            server = await client.get_server(f"http://{url_host}:{dlna_port}/")

        print("Server:", server.description.friendly_name)

        resolved = dict(tuner_ids)

        if any(value is None for value in resolved.values()):
            live_root = server.description.extensions.get(EXTENSION_KEY)

            if not live_root:
                raise RuntimeError("LiveTuner root not found")

            containers = await server.browse_all(live_root)

            suffix_to_type = {
                "DTTB": "GR",
                "BS": "BS",
                "CS": "CS",
            }

            detected = {}

            for container in containers:
                suffix = container.id.rsplit("/", 1)[-1]
                broadcast_type = suffix_to_type.get(suffix)

                if broadcast_type:
                    detected[broadcast_type] = container.id

            for broadcast_type in ("GR", "BS", "CS"):
                if resolved[broadcast_type] is None:
                    resolved[broadcast_type] = detected.get(broadcast_type)

        for broadcast_type in ("GR", "BS", "CS"):
            tuner_id = resolved[broadcast_type]

            if not tuner_id:
                print(f"{broadcast_type}: container not found")
                continue

            print()
            print("#" * 72)
            print(f"Browsing {broadcast_type}: {tuner_id}")

            items = await server.browse_all(tuner_id)
            print("Item count:", len(items))

            if not items:
                continue

            # 先頭1件の全属性を確認
            print_channel(broadcast_type, items[0], 0)

            # 番組情報らしき属性を持つ項目がほかにあるか全件確認
            print()
            print(f"--- Candidate field scan: {broadcast_type} ---")

            for index, item in enumerate(items):
                found = {}

                for name in CANDIDATE_FIELDS:
                    try:
                        value = getattr(item, name)
                    except Exception:
                        continue

                    if value is not None:
                        found[name] = value

                if found:
                    print(f"[{index}] {found}")

    print()
    print("Diagnostic completed.")


if __name__ == "__main__":
    asyncio.run(main())
