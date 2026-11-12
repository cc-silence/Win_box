"""Merge publisher-maintained entries with locally added entries."""
from copy import deepcopy
from uuid import uuid4

CONFIG_NAMES = ("software_items.json", "update_settings.json", "quick_settings.json", "command_items.json")


def _index(items, nested=False):
    if not isinstance(items, list):
        raise ValueError("Invalid item list")
    found = {}
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not item["id"]:
            raise ValueError("Configuration contains an item without a valid id")
        if item["id"] in found:
            raise ValueError("Configuration contains duplicate item ids")
        found[item["id"]] = item
        if nested and item.get("type") == "folder":
            for key, child in _index(item.get("children", []), True).items():
                if key in found:
                    raise ValueError("Configuration contains duplicate item ids")
                found[key] = child
    return found


def _assign_missing_ids(items, nested=False):
    if not isinstance(items, list):
        raise ValueError("Invalid item list")
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("Invalid configuration item")
        if not item.get("id"):
            item["id"] = str(uuid4())
        if nested and item.get("type") == "folder":
            _assign_missing_ids(item.get("children", []), True)


def merge_tree(local, official, retired=()):
    local = deepcopy(local)
    official_index = _index(official, True)
    _assign_missing_ids(local, True)
    _index(local, True)
    retired = set(retired) - set(official_index)
    custom_by_parent = {}

    def collect(items):
        result = []
        for item in items:
            source = official_index.get(item["id"])
            if source is not None:
                if (source.get("type") == "folder") != (item.get("type") == "folder"):
                    raise ValueError("Official item id has a conflicting type")
            elif item["id"] in retired:
                if item.get("type") == "folder":
                    result.extend(collect(item.get("children", [])))
            else:
                custom = deepcopy(item)
                if custom.get("type") == "folder":
                    custom["children"] = collect(item.get("children", []))
                result.append(custom)
        return result

    def gather(items):
        for item in items:
            if item["id"] in official_index and item.get("type") == "folder":
                custom_by_parent[item["id"]] = collect(item.get("children", []))
            if item.get("type") == "folder":
                gather(item.get("children", []))

    custom_root = collect(local)
    gather(local)
    def build(items):
        result = []
        for source in items:
            item = deepcopy(source)
            if item.get("type") == "folder":
                item["children"] = build(source.get("children", [])) + custom_by_parent.get(item["id"], [])
            result.append(item)
        return result
    merged = build(official) + custom_root
    _index(merged, True)
    return merged


def merge_flat(local, official, retired=()):
    local = deepcopy(local)
    _assign_missing_ids(local)
    _index(local)
    official_index = _index(official)
    result = []
    present = set()
    for item in local:
        item_id = item["id"]
        if item_id in retired and item_id not in official_index:
            continue
        result.append(deepcopy(official_index.get(item_id, item)))
        present.add(item_id)
    result.extend(deepcopy(item) for item in official if item["id"] not in present)
    for index, item in enumerate(result):
        item["sort_order"] = index
    return result


def merge_config(name, local, official, retired=()):
    if name not in CONFIG_NAMES or not isinstance(local, dict) or not isinstance(official, dict):
        raise ValueError("Invalid official configuration")
    result = deepcopy(local)
    if name == "update_settings.json":
        positions = result.get("display_positions", {})
        latest = official.get("display_positions", {})
        if not isinstance(positions, dict) or not isinstance(latest, dict):
            raise ValueError("Invalid display positions")
        local_scan = result.get("package_scan", {})
        result.update(deepcopy(official))
        latest_scan = result.get("package_scan", {})
        if isinstance(local_scan, dict) and isinstance(latest_scan, dict):
            old_ext = local_scan.get("custom_extensions", [])
            new_ext = latest_scan.get("custom_extensions", [])
            if isinstance(old_ext, list) and isinstance(new_ext, list):
                latest_scan["custom_extensions"] = list(dict.fromkeys(new_ext + old_ext))
        result["display_positions"] = deepcopy(latest)
        result["display_positions"]["items"] = merge_flat(positions.get("items", []), latest.get("items", []), retired)
        for item in result["display_positions"]["items"]:
            item.pop("sort_order", None)
    elif name == "software_items.json":
        result["items"] = merge_tree(local.get("items", []), official.get("items", []), retired)
    else:
        result["items"] = merge_flat(local.get("items", []), official.get("items", []), retired)
    return result
