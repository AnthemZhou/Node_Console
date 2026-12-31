"""Validate declarative plans without executing model code or editing the open tree."""

import math
import re

import bpy

ENUMS = (
    "operation",
    "data_type",
    "mode",
    "domain",
    "blend_type",
    "input_type",
    "noise_dimensions",
    "noise_type",
    "vector_type",
    "rotation_type",
    "transform_space",
)
NUMERIC = {"INT", "VALUE", "BOOLEAN", "VECTOR", "RGBA"}
LAYOUT_LABELS = {
    "AUTO": "Align selected nodes",
    "ROW": "Arrange in a row",
    "COLUMN": "Arrange in a column",
    "LEFT": "Align left",
    "RIGHT": "Align right",
    "TOP": "Align top",
    "BOTTOM": "Align bottom",
    "CENTER_X": "Align X centers",
    "CENTER_Y": "Align Y centers",
    "DISTRIBUTE_X": "Distribute horizontally",
    "DISTRIBUTE_Y": "Distribute vertically",
}
LAYOUT_SELECTION_ERROR = "Select at least two nodes other than frames or reroutes"
EXCLUDED = (
    "Group",
    "Script",
    "OutputFile",
    "FileOutput",
    "SimulationInput",
    "SimulationOutput",
    "RepeatInput",
    "RepeatOutput",
    "ForeachGeometryElementInput",
    "ForeachGeometryElementOutput",
    "ClosureInput",
    "ClosureOutput",
    "Bake",
    "Viewer",
)


def catalog(entries):
    return sorted(
        {
            e.node_type
            for e in entries
            if e.kind == "NODE"
            and e.node_type.startswith(("GeometryNode", "ShaderNode", "FunctionNode", "CompositorNode"))
            and not e.node_type.endswith(EXCLUDED)
            and not e.node_type.startswith("ShaderNodeOutput")
            and getattr(bpy.types, e.node_type, None) is not None
        }
    )


def _check(ok):
    if not ok:
        raise ValueError("Invalid node plan")


def title(node):
    return bpy.app.translations.pgettext_iface(node.bl_label, node.bl_rna.translation_context)


def socket_label(name):
    return bpy.app.translations.pgettext_iface(name)


def sockets(node, output):
    return [
        s
        for s in (node.outputs if output else node.inputs)
        if s.enabled and not s.is_unavailable and s.type != "CUSTOM"
    ]


def selection(tree, include):
    nodes = [n for n in tree.nodes if include and n.select]
    if len(nodes) > 16:
        raise ValueError("Select fewer nodes")
    return {f"s{i}": n for i, n in enumerate(nodes, 1)}


def can_arrange(node):
    # Moving a frame would also move its unselected descendants.
    return node.type not in {"FRAME", "REROUTE"}


def layout_nodes(selected):
    return {key: node for key, node in selected.items() if can_arrange(node)}


def layout_state(tree, selected):
    # Local only. Never send positions or Blender pointers to a provider.
    return tuple((key, tuple(node.location_absolute), tuple(node.dimensions), node.width, node.hide,
                  node.parent.as_pointer() if node.parent else None, tree.nodes.active == node)
                 for key, node in layout_nodes(selected).items())


def describe(node):
    def info(socket):
        data = {"id": socket.identifier, "type": socket.type, "linked": socket.is_linked}
        if not socket.is_output and not socket.is_linked and socket.type in NUMERIC:
            value = getattr(socket, "default_value", None)
            if value is not None:
                data["value"] = list(value) if hasattr(value, "__len__") else value
        return data

    return {
        "type": node.bl_idname,
        "inputs": [info(s) for s in sockets(node, False)],
        "outputs": [info(s) for s in sockets(node, True)],
        "settings": {k: v for k in ENUMS if isinstance(v := getattr(node, k, None), str)},
    }


def snapshot(tree, include):
    selected = selection(tree, include)
    ids = {node.as_pointer(): key for key, node in selected.items()}
    links = (
        [
            [
                ids[l.from_node.as_pointer()],
                l.from_socket.identifier,
                ids[l.to_node.as_pointer()],
                l.to_socket.identifier,
            ]
            for l in tree.links
            if l.from_node.as_pointer() in ids and l.to_node.as_pointer() in ids
        ]
        if ids
        else []
    )
    return {
        "tree": tree.bl_idname,
        "selected": {k: describe(n) for k, n in selected.items()},
        "links": links,
        "enum_properties": ENUMS,
    }, tuple(ids)


def _socket(node, output, key):
    items = sockets(node, output)
    if type(key) is int:
        _check(0 <= key < len(items))
        return items[key]
    _check(isinstance(key, str))
    matches = [s for s in items if s.identifier == key] or [s for s in items if s.name == key]
    _check(len(matches) == 1)
    return matches[0]


def _assign(socket, value):
    def finite(x):
        return type(x) in (float, int) and math.isfinite(x) and abs(x) <= 1e9

    kind = socket.type
    _check(kind in NUMERIC and hasattr(socket, "default_value"))
    if kind == "BOOLEAN":
        _check(type(value) is bool)
    elif kind in {"VECTOR", "RGBA"}:
        _check(isinstance(value, list) and len(value) == len(socket.default_value) and all(map(finite, value)))
    else:
        _check(finite(value) and (kind != "INT" or type(value) is int))
    socket.default_value = value
    actual = socket.default_value
    if isinstance(value, list):
        _check(all(math.isclose(a, b, rel_tol=1e-5, abs_tol=1e-7) for a, b in zip(actual, value)))
    else:
        _check(math.isclose(actual, value, rel_tol=1e-5, abs_tol=1e-7))


def _configure(node, spec):
    settings, defaults = spec.get("settings", {}), spec.get("inputs", {})
    _check(isinstance(settings, dict) and isinstance(defaults, dict))
    for key, value in settings.items():
        prop = node.bl_rna.properties.get(key)
        _check(key in ENUMS and prop and prop.type == "ENUM" and type(value) is str)
        setattr(node, key, value)
    for key, value in defaults.items():
        _assign(_socket(node, False, key), value)


def _validate_links(tree, nodes, links, existing):
    occupied, resolved, edges, counts = set(), [], {}, {}
    if existing:
        for link in tree.links:
            edges.setdefault(link.from_node.as_pointer(), set()).add(link.to_node.as_pointer())
            source = link.from_socket.as_pointer()
            counts[source] = counts.get(source, 0) + 1
    for link in links:
        _check(isinstance(link, list) and len(link) == 4)
        src, out, dst, inp = link
        _check(src in nodes and dst in nodes and src != dst)
        a, b = _socket(nodes[src], True, out), _socket(nodes[dst], False, inp)
        _check(not b.is_linked and b.as_pointer() not in occupied)
        counts[a.as_pointer()] = counts.get(a.as_pointer(), 0) + 1
        _check(not a.link_limit or counts[a.as_pointer()] <= a.link_limit)
        _check(a.type == b.type or {a.type, b.type} <= NUMERIC)
        occupied.add(b.as_pointer())
        start, end = nodes[src].as_pointer(), nodes[dst].as_pointer()
        pending, seen = [end], set()
        while pending:
            current = pending.pop()
            _check(current != start)
            if current not in seen:
                seen.add(current)
                pending.extend(edges.get(current, ()))
        edges.setdefault(start, set()).add(end)
        resolved.append((src, a, dst, b))
    return resolved


def prepare(tree, selected, allowed, response):
    _check(isinstance(response, dict) and response.keys() <= {"answer", "nodes", "links", "layout"})
    answer = response.get("answer", "")
    specs, links = response.get("nodes", []), response.get("links", [])
    _check(isinstance(answer, str) and isinstance(specs, list) and isinstance(links, list))
    if "layout" in response:
        layout = response["layout"]
        _check(tree.is_editable and not specs and not links)
        _check(isinstance(layout, dict) and layout.keys() <= {"mode", "gap"})
        mode = layout.get("mode")
        _check(isinstance(mode, str) and mode in LAYOUT_LABELS)
        if "gap" in layout:
            _check(mode in {"AUTO", "ROW", "COLUMN", "DISTRIBUTE_X", "DISTRIBUTE_Y"})
            _check(type(layout["gap"]) in (int, float) and 0 <= layout["gap"] <= 1000)
        if len(layout_nodes(selected)) < 2:
            raise ValueError(LAYOUT_SELECTION_ERROR)
        return {"layout": layout, "ghosts": {}, "routes": [], "links": []}
    _check(len(specs) <= 12 and len(links) <= 24 and (answer.strip() or specs or links))
    if not specs and not links:
        return None
    _check(tree.is_editable)
    nodes, ghosts = dict(selected), {}
    # Dedicated scratch tree: never instantiate proposed nodes in the user's graph.
    scratch = bpy.data.node_groups.new("Node Console Preview", tree.bl_idname) if specs else None
    try:
        for spec in specs:
            _check(isinstance(spec, dict) and spec.keys() <= {"id", "type", "settings", "inputs"})
            key, kind = spec["id"], spec["type"]
            _check(re.fullmatch(r"n[1-9][0-9]?", key) and key not in nodes and kind in allowed)
            node = scratch.nodes.new(kind)
            nodes[key] = node
            _configure(node, spec)
            visible = [sock for output in (True, False) for sock in sockets(node, output) if not sock.hide]
            ghosts[key] = {
                "label": title(node),
                "width": node.width,
                "height": max(180, 75 + 23 * len(visible)),
                "spec": spec,
            }
        resolved = _validate_links(tree, nodes, links, selected)
        routes = [(src, a.identifier, dst, b.identifier) for src, a, dst, b in resolved]
        wired = {(dst, inp) for _, _, dst, inp in routes}
        for key, ghost in ghosts.items():
            for name in ghost["spec"].get("inputs", {}):
                _check((key, _socket(nodes[key], False, name).identifier) not in wired)
        return {"ghosts": ghosts, "routes": routes, "links": links}
    finally:
        if scratch:
            bpy.data.node_groups.remove(scratch)


def _move_nodes(selected, positions):
    nodes = layout_nodes(selected)
    _check(len(nodes) >= 2 and nodes.keys() == positions.keys())
    original = {key: tuple(node.location) for key, node in nodes.items()}
    try:
        for key, node in nodes.items():
            # Targets are absolute, but location is relative to the parent frame.
            x, y = node.location_absolute
            tx, ty = positions[key]
            _check(math.isfinite(tx) and math.isfinite(ty))
            node.location = (original[key][0] + (tx - x), original[key][1] + (ty - y))
            _check(math.dist(node.location_absolute, (tx, ty)) < 0.05)
    except Exception:
        for key, node in nodes.items():
            node.location = original[key]
        raise


def apply(tree, selected, plan, positions):
    """Build on a preview copy or, after confirmation, the real tree."""
    if "layout" in plan:
        _check(tree.is_editable)
        _move_nodes(selected, positions)
        return []
    nodes, created, added = dict(selected), [], []
    previous = [n for n in tree.nodes if n.select]
    active = tree.nodes.active
    try:
        for key, ghost in plan["ghosts"].items():
            spec = ghost["spec"]
            node = tree.nodes.new(spec["type"])
            created.append(node)
            nodes[key] = node
            _configure(node, spec)
            node.location = positions[key]
        resolved = _validate_links(tree, nodes, plan["links"], selected)
        _check([(src, a.identifier, dst, b.identifier) for src, a, dst, b in resolved] == plan["routes"])
        for _, a, _, b in resolved:
            link = tree.links.new(a, b, verify_limits=False)
            added.append(link)
            _check(link.is_valid)
        if created:
            for node in previous:
                node.select = False
            for node in created:
                node.select = True
            tree.nodes.active = created[-1]
        return created
    except Exception:
        for link in reversed(added):
            tree.links.remove(link)
        for node in reversed(created):
            tree.nodes.remove(node)
        for node in previous:
            node.select = True
        tree.nodes.active = active
        raise
