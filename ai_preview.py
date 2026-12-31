"""Transient native node editor preview with a POST_PIXEL animated outline."""

import math
import time

import bpy
import gpu
from gpu_extras.batch import batch_for_shader

from . import ai_graph


def _arrange(tree, selected, layout, ui):
    nodes = ai_graph.layout_nodes(selected)
    # Work left-to-right or top-to-bottom in the same coordinate system.
    points = {k: [n.location_absolute.x, -n.location_absolute.y] for k, n in nodes.items()}
    sizes = {k: (n.dimensions.x / ui or n.width, n.dimensions.y / ui or n.height)
             for k, n in nodes.items()}
    mode = layout["mode"]
    if mode == "AUTO":
        xs, ys = zip(*points.values())
        mode = "ROW" if max(xs) - min(xs) >= max(ys) - min(ys) else "COLUMN"
    along = 0 if mode in {"ROW", "TOP", "BOTTOM", "CENTER_Y", "DISTRIBUTE_X"} else 1
    across = 1 - along
    order = sorted(points, key=lambda k: (points[k][along], points[k][across]))
    anchor = next((k for k in order if nodes[k] == tree.nodes.active), order[0])
    pivot = order.index(anchor)
    distribute = mode.startswith("DISTRIBUTE_")
    if not distribute:
        fraction = {"BOTTOM": 1, "RIGHT": 1, "CENTER_X": 0.5, "CENTER_Y": 0.5}.get(mode, 0)
        edge = points[anchor][across] + sizes[anchor][across] * fraction
        for key in order:
            points[key][across] = edge - sizes[key][across] * fraction

    gap = layout.get("gap")
    if distribute and gap is None:
        # Keep outer edges fixed when there is room for all node widths/heights.
        end = max(points[k][along] + sizes[k][along] for k in order)
        free = end - points[order[0]][along] - sum(sizes[k][along] for k in order)
        if free >= 0:
            gap, pivot = free / (len(order) - 1), 0
    if gap is None and (distribute or mode in {"ROW", "COLUMN"}):
        gap = 60 if along == 0 else 35

    # Edge alignment preserves existing spacing unless nodes would overlap.
    # Walk outwards so the reference node itself never jumps.
    for direction in (-1, 1):
        previous = order[pivot]
        for i in range(pivot + direction, len(order) if direction > 0 else -1, direction):
            key = order[i]
            extent = sizes[previous if direction > 0 else key][along]
            target = points[previous][along] + direction * (extent + (20 if gap is None else gap))
            if gap is not None or direction * (points[key][along] - target) < 0:
                points[key][along] = target
            previous = key
    return {key: (x, -y) for key, (x, y) in points.items()}


def layout(tree, selected, plan, cursor, ui, region=None, panel=None):
    if "layout" in plan:
        return _arrange(tree, selected, plan["layout"], ui)
    ghosts = plan["ghosts"]
    # Layer the DAG toward the chosen destination, avoiding occupied node bounds.
    levels = dict.fromkeys(ghosts, 0)
    for _ in ghosts:
        for src, _, dst, _ in plan["routes"]:
            if src in levels and dst in levels:
                levels[dst] = max(levels[dst], levels[src] + 1)
    width = max((g["width"] for g in ghosts.values()), default=150) + 75
    x, y = cursor
    roots = [selected[d] for _, _, d, _ in plan["routes"] if d in selected]
    sources = [selected[s] for s, _, _, _ in plan["routes"] if s in selected]
    if roots:
        x, y = roots[0].location_absolute
        x -= width * (1 + max(levels.values(), default=0))
    elif sources:
        x, y = sources[0].location_absolute
        x += sources[0].width + 75
    occupied = []
    if region and panel:
        # With no target the cursor sits inside the prompt. Reserve room for
        # the answer and its action row before choosing a free spot.
        px, py, pw, ph = panel
        view = region.view2d
        top = min(region.height, py + ph + 125 * ui)
        bottom = py - 38 * ui
        lx, ty = view.region_to_view(px, top)
        rx, by = view.region_to_view(px + pw, bottom)
        occupied.append((lx / ui, ty / ui, (rx - lx) / ui, (ty - by) / ui))
        if not roots and not sources:
            vx, vy = view.region_to_view(0, 0)
            edge, ceiling = view.region_to_view(region.width, region.height)
            span = width * (1 + max(levels.values(), default=0))
            high = min(ceiling / ui - 40, max(ty / ui, vy / ui + 280))
            if lx - vx > span * ui:
                x, y = lx / ui - span, high
            elif edge - rx > span * ui:
                x, y = rx / ui + 40, high
            else:
                x, y = lx / ui, by / ui - 40
    for node in tree.nodes:
        if node.type != "FRAME":
            nx, ny = node.location_absolute
            occupied.append((nx, ny, node.width, max(90, node.dimensions.y / ui)))
    result = {}
    for key, level in levels.items():
        gx, gy = x + width * level, y
        ghost = ghosts[key]
        h = ghost["height"]
        for nx, ny, nw, nh in sorted(occupied, key=lambda box: -box[1]):
            if gx < nx + nw + 18 and gx + ghost["width"] + 18 > nx and gy > ny - nh - 25 and gy - h < ny + 25:
                gy = ny - nh - 32
        occupied.append((gx, gy, ghost["width"], h))
        result[key] = (gx, gy)
    return result


class NativePreview:
    """Display a disposable graph on the current editor's path, never in a modifier."""

    def __init__(self, context, source, selected, plan, positions):
        self.source = source
        self.original_size = (len(source.nodes), len(source.links))
        self.space = context.space_data
        self.tree = self.owner = None
        self.created = []
        self.highlighted = []
        self._handlers = (bpy.app.handlers.save_pre, bpy.app.handlers.load_pre,
                          bpy.app.handlers.undo_pre, bpy.app.handlers.redo_pre)
        try:
            if source.is_embedded_data:
                # An embedded tree cannot be freed as a standalone node group.
                owner = self.space.id
                if not isinstance(owner, (bpy.types.Material, bpy.types.World, bpy.types.Light)) or owner.node_tree != source:
                    raise ValueError("Unsupported embedded node tree")
                self.owner = owner.copy()
                self.tree = self.owner.node_tree
            else:
                self.tree = source.copy()
                self.owner = self.tree
            self.owner.use_fake_user = False
            self.owner.name = "Node Console Preview"
            refs = {key: self.tree.nodes[node.name] for key, node in selected.items()}
            self.created = ai_graph.apply(self.tree, refs, plan, positions)
            self.highlighted = [refs[key] for key in positions] if "layout" in plan else self.created
            self.space.path.append(self.tree)
            if self.space.edit_tree != self.tree:
                raise ValueError("Could not show native preview")
            for handlers in self._handlers:
                handlers.append(self.close)
        except Exception:
            self.close()
            raise

    def close(self, *_):
        for handlers in self._handlers:
            if self.close in handlers:
                handlers.remove(self.close)
        if self.owner is None:
            return
        try:
            if self.tree and self.space.edit_tree == self.tree:
                self.space.path.pop()
        except (ReferenceError, RuntimeError):
            # The area may have closed or been replaced.
            pass
        owner, self.owner = self.owner, None
        self.created = []
        self.highlighted = []
        self.tree = None
        if isinstance(owner, bpy.types.NodeTree):
            bpy.data.node_groups.remove(owner)
        elif isinstance(owner, bpy.types.Material):
            bpy.data.materials.remove(owner)
        elif isinstance(owner, bpy.types.World):
            bpy.data.worlds.remove(owner)
        elif isinstance(owner, bpy.types.Light):
            bpy.data.lights.remove(owner)

    def draw(self, nc, context):
        # Blender draws the sockets, controls, selection and links. Overlay only
        # a moving outline, using actual dimensions after the first layout pass.
        region = context.region
        view = region.view2d
        ui = context.preferences.system.ui_scale
        scale = min(2.2, max(0.85, nc._ui_scale()))
        vertices = []
        phase = time.monotonic() * 38 * scale
        for node in self.highlighted:
            x, y = node.location_absolute
            w, h = node.dimensions
            if w <= 0 or h <= 0:
                continue
            left, top = view.view_to_region(x * ui, y * ui, clip=False)
            right, bottom = view.view_to_region(x * ui + w, y * ui - h, clip=False)
            if right < 0 or left > region.width or top < 0 or bottom > region.height:
                continue
            pad = 4 * scale
            _outline(vertices, left - pad, bottom - pad, right + pad, top + pad, scale, phase)
        if not vertices:
            return
        shader = nc._uniform_shader()
        batch = batch_for_shader(shader, "TRIS", {"pos": vertices})
        previous = gpu.state.blend_get()
        try:
            gpu.state.blend_set("ALPHA")
            shader.bind()
            shader.uniform_float("color", (0.53, 0.9, 0.78, 0.86))
            batch.draw(shader)
        finally:
            gpu.state.blend_set(previous)


def _outline(vertices, left, bottom, right, top, scale, phase):
    radius = min(9 * scale, (right - left) / 2, (top - bottom) / 2)
    corners = ((right - radius, top - radius), (right - radius, bottom + radius),
               (left + radius, bottom + radius), (left + radius, top - radius))
    points = []
    for i, (cx, cy) in enumerate(corners):
        for j in range(6):
            angle = (1 - i - j / 5) * math.pi / 2
            points.append((cx + radius * math.cos(angle), cy + radius * math.sin(angle)))
    points.append(points[0])
    perimeter = sum(math.dist(a, b) for a, b in zip(points, points[1:]))
    period = perimeter / max(1, round(perimeter / (23 * scale)))
    offset = -phase % period
    for (x, y), (ex, ey) in zip(points, points[1:]):
        length = math.hypot(ex - x, ey - y)
        if length < 0.001:
            continue
        dx, dy = (ex - x) / length, (ey - y) / length
        ox, oy = -dy * scale * 0.6, dx * scale * 0.6
        start = -offset
        while start < length:
            a, b = max(0, start), min(length, start + 0.59 * period)
            if b > a:
                ax, ay = x + dx * a, y + dy * a
                bx, by = x + dx * b, y + dy * b
                p, q = (ax - ox, ay - oy), (ax + ox, ay + oy)
                r, s = (bx + ox, by + oy), (bx - ox, by - oy)
                vertices.extend((p, q, r, p, r, s))
            start += period
        offset = (offset + length) % period
