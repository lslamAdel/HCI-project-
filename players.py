"""Registered Skribble players and their phones.

A player is signed in when their phone's Bluetooth address is detected nearby.
There is no registration: add or edit players here.

How to find a phone's Bluetooth address:
  Android: Settings > About phone > Status (or "Hardware info") > Bluetooth address
  iPhone:  Settings > General > About > Bluetooth

Replace the placeholder addresses below with your team's real ones.
tone = avatar colour: yellow, blue, green, pink, purple, coral
"""

from services.admin_store import DEFAULT_CONFIG, get_players

PLAYERS = DEFAULT_CONFIG["players"]


def all_players():
    return get_players()


def normalize(address):
    """'aa-bb-cc-dd-ee-ff' and 'AA:BB:CC:DD:EE:FF' are the same device."""
    return address.strip().upper().replace("-", ":")


def by_id(player_id):
    return next((p for p in all_players() if p["id"] == player_id), None)


def by_name(name):
    return next((p for p in all_players() if p["name"] == name), None)


def by_address(address):
    address = normalize(address)
    return next((p for p in all_players() if normalize(p["bt_address"]) == address), None)
