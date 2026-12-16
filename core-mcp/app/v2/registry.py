import re
from typing import NamedTuple


class Attribute(NamedTuple):
    name: str
    cardinality: str
    value_type: str


SINGLE_VALUED = {
    "os": "text",
    "shell": "text",
    "hostname": "text",
    "tailscale_ip": "ip",
    "lan_ip": "ip",
    "version": "version",
    "status": "text",
    "repo_path": "path",
    "role": "text",
    "location": "text",
}

MULTI_VALUED = {
    "runs_on": "entity",
    "uses": "entity",
    "depends_on": "entity",
    "part_of": "entity",
    "works_on": "entity",
    "bind_ip": "ip",
    "port": "port",
    "url": "url",
    "email": "text",
    "language": "text",
}

SEED = tuple(
    [Attribute(name, "one", value_type) for name, value_type in SINGLE_VALUED.items()]
    + [Attribute(name, "many", value_type) for name, value_type in MULTI_VALUED.items()]
)

MACHINE_FACTS = frozenset({"os", "hostname", "tailscale_ip", "lan_ip"})
SOFTWARE_KINDS = frozenset({"service", "technology"})

TARGET_KINDS = {"runs_on": "machine", "part_of": "project", "works_on": "project"}

ALIASES = {
    "operating_system": "os",
    "tailnet_ip": "tailscale_ip",
    "tailscale_address": "tailscale_ip",
    "local_ip": "lan_ip",
    "private_ip": "lan_ip",
    "state": "status",
    "hosted_on": "runs_on",
    "installed_on": "runs_on",
    "requires": "depends_on",
    "needs": "depends_on",
    "bind_address": "bind_ip",
    "binds_to": "bind_ip",
    "listen_port": "port",
    "endpoint": "url",
}

_NOT_SNAKE = re.compile(r"[^a-z0-9]+")


def normalize_name(name: str) -> str:
    return " ".join(name.split()).casefold()


def normalize_attribute(name: str) -> str:
    snake = _NOT_SNAKE.sub("_", name.casefold()).strip("_")
    return ALIASES.get(snake, snake)


def normalize_value(value: str) -> str:
    return " ".join(value.split()).casefold()
