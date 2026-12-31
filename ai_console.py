"""AI mode for the same Shift+A operator, keyboard and IME session."""

from collections import OrderedDict
import time

import bpy
import gpu
from gpu_extras.batch import batch_for_shader

from . import ai_client, ai_graph, ai_preview

ACCENT = (0.56, 0.87, 0.76, 1)
RUNNING = {"RUNNING_MODAL"}
SWITCH_SPACE = 38
RESIZE_SECONDS = 0.18
CHAT_SECONDS = 0.22
# Local scrollback is separate from the three turns included in a request.
_conversations = OrderedDict()
POINTER_BUTTONS = {"LEFTMOUSE", "MIDDLEMOUSE", "RIGHTMOUSE"}
WHEEL_STEPS = {"WHEELUPMOUSE": 1, "WHEELINMOUSE": 1, "WHEELDOWNMOUSE": -1, "WHEELOUTMOUSE": -1}
SCROLL_EVENTS = WHEEL_STEPS.keys() | {"TRACKPADPAN", "TRACKPADZOOM", "MOUSEPAN"}


def _tree(context):
    return context.space_data.edit_tree or context.space_data.node_tree


def _local_layout(nc, prompt):
    # Match complete commands only. Questions and negations belong to the model.
    command = " ".join(prompt.casefold().split())
    if command in {"对齐节点", "对齐选中的节点", "自动对齐", "align nodes", "align the selected nodes"}:
        return "AUTO"
    for mode, label in ai_graph.LAYOUT_LABELS.items():
        if command == label.casefold() or any(command == catalog[label].casefold()
                                              for catalog in nc.UI_TEXT.values() if label in catalog):
            return mode
    return None


def _model_label(model):
    if model == "claude-sonnet-5-6":
        return "Sonnet 5.6"
    if model == "deepseek-flash":
        return "DeepSeek Flash"
    return "GPT-" + model[4:] if model.startswith("gpt-") else model


def _paper_plane(nc, x, y, s, color):
    # Two folded wings with a narrow gap along the centre crease.
    points = ((-8, 1), (8, 8), (-1, -1), (-8, 1), (-1, -1), (-3, -2), (8, 8), (1, -8), (-1.5, -3))
    # Inset just the glyph by one screen pixel on each side.
    s = max(0, 16 * s - 2) / 16
    shader = nc._uniform_shader()
    batch = batch_for_shader(shader, "TRIS", {"pos": [(x + a * s, y + b * s) for a, b in points]})
    shader.bind()
    shader.uniform_float("color", color)
    batch.draw(shader)


def _wrap(nc, text, size, width):
    # Measure complete lines, not every growing prefix of an arbitrary response.
    result = []
    for line in text.replace("\r", "").split("\n"):
        if not line:
            result.append("")
            continue
        while line:
            hi = min(128, len(line))
            while hi < len(line) and nc._text_width(line[:hi], size) <= width:
                hi = min(hi * 2, len(line))
            if nc._text_width(line[:hi], size) <= width:
                break
            lo = 1
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if nc._text_width(line[:mid], size) <= width:
                    lo = mid
                else:
                    hi = mid - 1
            # Avoid wasting half a Chinese line at the last English space.
            cut = lo
            while cut > 1 and cut < len(line) and line[cut] in "。，、；：！？）」】":
                cut -= 1
            if cut < len(line) and line[cut].isascii() and line[cut].isalnum():
                start = cut
                while start and line[start - 1].isascii() and line[start - 1].isalnum():
                    start -= 1
                if start > lo // 2:
                    cut = start
            result.append(line[:cut].rstrip())
            line = line[cut:].lstrip()
        if line:
            result.append(line)
    return result


def _fade_history(nc, left, right, top, height):
    shader = gpu.shader.from_builtin("SMOOTH_COLOR")
    rgb = nc.PANEL_BACKGROUND[:3]
    batch = batch_for_shader(shader, "TRI_FAN", {
        "pos": [(left, top), (right, top), (right, top - height), (left, top - height)],
        "color": [(*rgb, 1.0)] * 2 + [(*rgb, 0.0)] * 2,
    })
    blend = gpu.state.blend_get()
    try:
        gpu.state.blend_set("ALPHA")
        shader.bind()
        batch.draw(shader)
    finally:
        gpu.state.blend_set(blend)


class Assistant:
    def __init__(self, nc):
        self.nc = nc
        self.enabled = False
        self.compact = False
        self.include = True
        self.history = []
        self.chat_key = None
        self.sent_at = self.reply_at = 0
        self.question = self.answer = self.error = ""
        self.job = self.plan = self.timer = None
        self.native = None
        self.menu = False
        self.drag = None
        self.position = None
        prefs = nc._preferences()
        self.destination = ai_client.destination(prefs)
        provider = self.destination[0]
        self.models = ai_client.models(getattr(prefs, ai_client.MODEL_FIELDS[provider], ""), provider)
        self.model = self.models[0]
        self.controls = {}
        self.hover = None
        self.scroll = 0
        self.scroll_max = self.scroll_step = 0
        self.scroll_drag = None
        self.start = 0
        self.switch = None
        self.animate_until = 0
        self.resize_start = 0
        self.resize_from = self.resize_target = (0, 0, 0)
        self.cache = None
        self.canvas_button = None
        self.hover_since = 0

    def _animate(self, context):
        self.animate_until = time.monotonic() + 0.25
        if not self.timer:
            self.timer = context.window_manager.event_timer_add(1 / 60, window=context.window)

    def _heights(self, field_extra, body_height, chat_height):
        # Retarget from the current frame if another line wraps mid-transition.
        now = time.monotonic()
        phase = min(1.0, (now - self.resize_start) / RESIZE_SECONDS)
        current = tuple(b + (a - b) * (1 - phase) ** 3 for a, b in zip(self.resize_from, self.resize_target))
        target = (field_extra, body_height, chat_height)
        if self.resize_target != target:
            self.resize_from = current if self.timer else target
            self.resize_target = target
            self.resize_start = now
            self.animate_until = max(self.animate_until, now + RESIZE_SECONDS)
            return self.resize_from
        return current

    def _stop_animation(self, context):
        if self.timer:
            context.window_manager.event_timer_remove(self.timer)
            self.timer = None

    @property
    def preview(self):
        return self.native is not None and self.native.tree is not None

    def _hide_preview(self):
        if self.native:
            self.native.close()
            self.native = None

    def _show_preview(self, context):
        tree = _tree(context)
        self.native = ai_preview.NativePreview(context, tree, self._selected(tree), self.plan, self.positions)
        self._animate(context)

    def _prepare_preview(self, op, context, response):
        tree = _tree(context)
        selected = self._selected(tree)
        self.plan = ai_graph.prepare(tree, selected, self.allowed, response)
        if self.plan:
            self.positions = ai_preview.layout(
                tree, selected, self.plan, context.space_data.cursor_location,
                context.preferences.system.ui_scale, context.region, op._panel_rect,
            )
            self._show_preview(context)

    def _conversation(self, tree):
        key = (tree.session_uid, self.destination, self.model, self.include)
        if key != self.chat_key:
            self.chat_key = key
            self.history = _conversations.setdefault(key, [])
            _conversations.move_to_end(key)
            while len(_conversations) > 12:
                _conversations.popitem(last=False)
            self.scroll = 0
            self.cache = None

    def stop(self, context):
        self._stop_animation(context)
        if self.job:
            self.job.cancel()
            self.job = None
        self._hide_preview()
        self.drag = None
        self.scroll_drag = None

    def toggle(self, op, context):
        if self.job and not op._query:
            op._query = self.question
            self.question = ""
        self.stop(context)
        self.start = time.monotonic()
        self.enabled = not self.enabled
        self.canvas_button = None
        self.menu = False
        self.controls.clear()
        self.hover = None
        if self.enabled:
            self.resize_from = self.resize_target = (0, 0, 0)
            self._conversation(_tree(context))
            self.snippet, op._snippet_mode = op._snippet_mode, False
            op._close_context_menu()
        else:
            op._snippet_mode = self.snippet
            op._refresh_query_results()
        self._animate(context)
        op._tag_owner_redraw(context)

    def _send(self, op, context):
        if not self.enabled or self.job or not op._query.strip() or getattr(op, "_ime_preedit", ""):
            return
        prefs = self.nc._preferences()
        if not getattr(prefs, "ai_enabled", False):
            return
        self._hide_preview()
        self.plan = None
        self.menu = False
        self.sent_at = time.monotonic()
        self.error = self.answer = ""
        self.scroll = 0
        self.question = op._query.strip()
        self.controls.clear()
        t = self.nc._ui_text
        mode = _local_layout(self.nc, self.question)
        try:
            tree = _tree(context)
            self.snapshot, self.ids = ai_graph.snapshot(tree, self.include)
            self.layout_origin = ai_graph.layout_state(tree, ai_graph.selection(tree, self.include))
            if mode:
                # A local action does not become part of future API history.
                self.allowed = ()
                self._prepare_preview(op, context, {"layout": {"mode": mode}})
                op._query = self.question = ""
                return
            if not getattr(bpy.app, "online_access", True):
                self.error = t("Enable Allow Online Access in Blender Preferences > System")
                return
            if ai_client.destination(prefs) != self.destination:
                self.error = t("AI provider changed. Reopen Node Console.")
                return
            self.allowed = ai_graph.catalog(self.nc.NODE_SEARCH_ENTRIES)
            data = ai_client.request_data(
                self.destination[1],
                getattr(prefs, "ai_key", ""),
                self.model,
                self.question,
                dict(self.snapshot, available=self.allowed, language=self.nc._ui_language()),
                self.history,
                provider=self.destination[0],
            )
            self.job = ai_client.RequestJob(data)
            op._query = ""
        except (ValueError, KeyError, TypeError, RuntimeError, ReferenceError, AttributeError, OverflowError, OSError) as exc:
            self.plan = None
            if str(exc) in self.nc.UI_TEXT["zh"]:
                self.error = t(str(exc))
            elif mode:
                self.error = t("Invalid node plan")
            else:
                self.error = t("Invalid AI endpoint" if isinstance(exc, ValueError) else "AI connection failed")

    def _selected(self, tree):
        if ai_graph.snapshot(tree, self.include) != (self.snapshot, self.ids):
            raise ValueError("Selection changed")
        selected = ai_graph.selection(tree, self.include)
        if self.plan and "layout" in self.plan and ai_graph.layout_state(tree, selected) != self.layout_origin:
            raise ValueError("Selection changed")
        return selected

    def tick(self, op, context):
        if self.plan:
            source = self.native.source if self.preview else _tree(context)
            resized = self.preview and self.native.original_size != (len(source.nodes), len(source.links))
            if resized or (self.include and tuple(n.as_pointer() for n in source.nodes if n.select) != self.ids):
                self._hide_preview()
                self.plan = None
                self.error = self.nc._ui_text("Selection changed")
                self.scroll = 0
                self._animate(context)
        if self.timer and not self.preview and time.monotonic() >= self.animate_until:
            self._stop_animation(context)
        if not self.job:
            return
        result = self.job.poll()
        if result is None:
            return
        self.job.cancel()
        self.job = None
        self.reply_at = time.monotonic()
        self._animate(context)
        t = self.nc._ui_text
        if "error" in result:
            self.error = t(result["error"])
        else:
            try:
                response = result["result"]
                self._prepare_preview(op, context, response)
                self.answer = response.get("answer", "").strip()[:4000]
                self.history.append((self.question, self.answer))
                del self.history[:-50]
            except (KeyError, TypeError, ValueError, RuntimeError, AttributeError, OverflowError, ReferenceError) as exc:
                self.plan = None
                self.error = t(str(exc) if str(exc) in {"Selection changed", ai_graph.LAYOUT_SELECTION_ERROR}
                               else "Invalid node plan")
        if self.error and not op._query and not getattr(op, "_ime_preedit", ""):
            op._query = self.question

    def _target(self, event):
        x, y = event.mouse_region_x, event.mouse_region_y
        for key, (rx, ry, w, h) in reversed(self.controls.items()):
            if rx <= x <= rx + w and ry <= y <= ry + h:
                return key
        return None

    def _click(self, op, context, action):
        if action == "model":
            self.menu = not self.menu
        elif self.menu:
            self.menu = False
            if isinstance(action, int) and self.model != self.models[action]:
                self.model = self.models[action]
                self._reset_reply()
                self._conversation(_tree(context))
        elif action == "send" and time.monotonic() - self.start >= 0.2:
            self.hover = None
            self._send(op, context)
        elif action == "stop":
            self.stop(context)
            op._query = op._query or self.question
            self.question = ""
        elif action == "include":
            self.include = not self.include
            self._reset_reply()
            self._conversation(_tree(context))
        elif action == "clear":
            self.clear()
        elif action == "cancel":
            self._hide_preview()
        elif action == "preview" and self.plan:
            try:
                self._show_preview(context)
            except (ValueError, KeyError, AttributeError, RuntimeError, ReferenceError):
                self.plan = None
                self.error = self.nc._ui_text("Selection changed")
        elif action == "apply" and self.preview:
            try:
                self._hide_preview()
                tree = _tree(context)
                ai_graph.apply(tree, self._selected(tree), self.plan, self.positions)
            except (
                KeyError,
                TypeError,
                ValueError,
                RuntimeError,
                AttributeError,
                OverflowError,
                ReferenceError,
            ) as exc:
                self.plan = None
                self._hide_preview()
                self.error = self.nc._ui_text(
                    "Selection changed" if str(exc) == "Selection changed" else "Invalid node plan"
                )
            else:
                return op._finish(context, {"FINISHED"})
        elif action == "example":
            op._query = self.nc._ui_text("Explain the selected nodes")
        elif action == "align":
            op._query = self.nc._ui_text(ai_graph.LAYOUT_LABELS["AUTO"])
        elif action == "build":
            op._query = self.nc._ui_text("Create a random scale from 0.5 to 1.5 and connect it to Scale")
        self.controls.clear()
        return RUNNING

    def clear(self):
        self.history.clear()
        self._reset_reply()

    def _reset_reply(self):
        self._hide_preview()
        self.question = self.answer = self.error = ""
        self.plan = None
        self.sent_at = self.reply_at = 0
        self.cache = None
        self.scroll = 0

    def _canvas_event(self, op, context, event, action):
        # A box selection, node move or pan must keep its initial owner even
        # when the pointer crosses the panel before the button is released.
        if self.canvas_button:
            if event.type == self.canvas_button and event.value == "RELEASE":
                self.canvas_button = None
                op._tag_owner_redraw(context)
                return True
            if event.type in {"MOUSEMOVE", "INBETWEEN_MOUSEMOVE"}:
                return True
            if event.type == self.canvas_button and event.value == "CLICK_DRAG":
                return True
            if event.value == "PRESS":
                self.canvas_button = None
        if event.type not in POINTER_BUTTONS | SCROLL_EVENTS | {"MOUSEMOVE", "INBETWEEN_MOUSEMOVE"}:
            return False
        if action is not None or op._mouse_in_panel(event):
            return False
        if event.type in POINTER_BUTTONS and event.value == "PRESS":
            if self.preview and event.type != "MIDDLEMOUSE":
                self._hide_preview()
            self.canvas_button = event.type
            self.menu = False
            op._tag_owner_redraw(context)
        return True

    def _scroll_chat(self, event):
        # The node list quantizes pans and queues excess rows. A transcript
        # instead follows each pixel delta, clamping even between redraws.
        if event.type in {"TRACKPADPAN", "MOUSEPAN"}:
            delta = event.mouse_prev_y - event.mouse_y
        else:
            delta = WHEEL_STEPS.get(event.type, 0) * self.scroll_step
        self.scroll = min(self.scroll_max, max(0, self.scroll + delta))

    def modal(self, op, context, event):
        press = event.value == "PRESS"
        mouse = event.type in POINTER_BUTTONS or event.type == "MOUSEMOVE"
        action = self._target(event) if mouse else None
        hover = None if action == "switch" else action
        if event.type == "MOUSEMOVE" and self.hover != hover:
            self.hover = hover
            self.hover_since = time.monotonic()
            op._tag_owner_redraw(context)
        if press and event.type == "LEFTMOUSE" and action == "switch" and not getattr(op, "_ime_preedit", ""):
            self.toggle(op, context)
            return RUNNING
        if not self.enabled:
            return None
        if event.type == "WINDOW_DEACTIVATE":
            return op._finish(context, {"CANCELLED"})
        if self.scroll_drag is not None or (press and event.type == "LEFTMOUSE" and action == "scroll"):
            if self.scroll_drag is None:
                self.scroll_drag = event.mouse_region_y - self.controls["scroll"][1]
            if event.type == "ESC" or (event.type == "LEFTMOUSE" and event.value == "RELEASE"):
                self.scroll_drag = None
            elif event.type in {"MOUSEMOVE", "INBETWEEN_MOUSEMOVE"}:
                fraction = (event.mouse_region_y - self.scroll_drag - self.track_y) / self.track_travel
                self.scroll = self.scroll_max * max(0, min(1, fraction))
                op._tag_owner_redraw(context)
            return RUNNING
        if self.drag is not None:
            dx, dy = self.drag
            if event.type in {"MOUSEMOVE", "INBETWEEN_MOUSEMOVE"}:
                self.position = (event.mouse_region_x - dx, event.mouse_region_y - dy)
                op._tag_owner_redraw(context)
            if (event.type == "LEFTMOUSE" and event.value == "RELEASE") or event.type == "ESC":
                self.drag = None
            return RUNNING
        if (press and event.type == "LEFTMOUSE" and action is None and not self.menu
                and not self.canvas_button and op._mouse_in_panel(event)):
            _, y, _, h = op._search_field_rect
            self.drag = (event.mouse_region_x - op._panel_rect[0], event.mouse_region_y - y - h)
            return RUNNING
        if self._canvas_event(op, context, event, action):
            return {"PASS_THROUGH"}
        before = (op._query, self.question, self.error, self.model)
        if event.type in SCROLL_EVENTS:
            self._scroll_chat(event)
        elif not press:
            return RUNNING
        elif event.type == "ESC":
            if self.menu:
                self.menu = False
            elif self.job:
                self._click(op, context, "stop")
            elif self.preview:
                self._hide_preview()
            else:
                self.toggle(op, context)
        elif event.type == "LEFTMOUSE":
            result = self._click(op, context, action)
            if result != RUNNING:
                return result
        elif event.type in {"RET", "NUMPAD_ENTER"}:
            if getattr(op, "_ime_preedit", "") or getattr(event, "is_repeat", False):
                return RUNNING
            if self.menu:
                self.menu = False
            elif getattr(event, "shift", False):
                op._query += "\n"
            elif self.preview and not op._query.strip():
                return self._click(op, context, "apply")
            else:
                self._send(op, context)
        elif event.type == "V" and (event.ctrl or event.oskey):
            op._query += context.window_manager.clipboard
        elif event.type == "BACK_SPACE":
            op._query = op._query[:-1]
        elif event.type in {"DEL", "FORWARD_DEL"}:
            op._query = ""
        elif event.unicode and not (event.ctrl or event.alt or event.oskey):
            op._query += event.unicode
        if self.enabled and before != (op._query, self.question, self.error, self.model):
            self._animate(context)
        op._tag_owner_redraw(context)
        return RUNNING

    def draw_switch(self, op, scale):
        nc = self.nc
        if not self.enabled:
            self.controls.clear()
        x, y, w, h = op._search_field_rect
        height = nc._scaled(nc.SEARCH_HEIGHT, scale)
        left = x + w + nc._scaled(7, scale)
        bottom = y + h - height
        width = nc._scaled(SWITCH_SPACE, scale) - nc._scaled(7, scale)
        self.switch = self.controls["switch"] = (left, bottom, width, height)
        phase = min(1, (time.monotonic() - self.start) / 0.15)
        amount = phase if self.enabled else 1 - phase
        fill = nc._blend_color((0.16, 0.34, 0.29, 1), amount, (0.15, 0.15, 0.16, 1))
        border = nc._blend_color((0.31, 0.56, 0.48, 1), amount, nc.BORDER_COLOR)
        color = nc._blend_color(ACCENT, amount, nc.SECONDARY_TEXT_COLOR)
        radius = max(4, nc._scaled(5, scale) - 1)
        nc._draw_rounded_panel(*self.switch, radius, fill, border)
        nc._draw_centered_text("AI", *self.switch, nc._scaled(11, scale), color)

    def _draw_tools(self, model_label, model_w, font, right, y, s, ready):
        nc = self.nc
        active = self.job is not None
        action = "stop" if active else "send"
        edge = nc._scaled(nc.SEARCH_HEIGHT, s)
        sx, sy = right - s - edge, y
        mx = sx - 3 * s - model_w
        selectable = len(self.models) > 1 and not active
        if selectable:
            self.controls["model"] = (mx, sy, model_w, edge)
        if self.hover == "model" and selectable:
            nc._draw_rounded_rect(mx, sy, model_w, edge, 4 * s, nc.HIGHLIGHT_COLOR)
        nc._draw_centered_text(
            nc._clip_text(model_label, model_w - 6 * s, font),
            mx,
            sy + 0.6 * s,
            model_w,
            edge,
            font,
            nc.TEXT_COLOR if self.hover == "model" else nc.MUTED_TEXT_COLOR,
        )
        self.controls[action] = sx, sy, edge, edge
        enabled = ready and not active
        fill = ACCENT if enabled else (0.18, 0.2, 0.2, 1)
        if self.hover == action and (enabled or active):
            fill = (0.69, 0.94, 0.84, 1) if enabled else nc.HIGHLIGHT_COLOR
        inset = nc._scaled(2, s)
        nc._draw_rounded_rect(sx + inset, sy + inset, edge - 2 * inset, edge - 2 * inset, 4 * s, fill)
        cx, cy = sx + edge / 2, sy + edge / 2
        if active:
            nc._draw_rounded_rect(cx - 4 * s, cy - 4 * s, 8 * s, 8 * s, 1.5 * s, nc.TEXT_COLOR)
        else:
            _paper_plane(nc, cx, cy, s, (0.06, 0.16, 0.14, 1) if enabled else nc.MUTED_TEXT_COLOR)

    def _chat_layout(self, detail, active, width, size, row, scale):
        nc = self.nc
        key = (tuple(self.history), self.question, self.error, detail, active, width, size, row, scale,
               self.sent_at, self.reply_at)
        if self.cache and self.cache[0] == key:
            return self.cache[1]
        blocks = []
        total = 0

        def message(user, text, stamp=0):
            nonlocal total
            if not text:
                return
            wrapped = _wrap(nc, text, size, width * 0.8 if user else width)
            extent = max(nc._text_width(line, size) for line in wrapped) if user else 0
            if blocks:
                total += nc._scaled(15 if user else 9, scale)
            blocks.append((total, user, wrapped, stamp, extent))
            total += len(wrapped) * row

        for i, (question, answer) in enumerate(self.history):
            latest = i == len(self.history) - 1 and not active and question == self.question
            message(True, question, self.sent_at if latest else 0)
            message(False, detail if latest and detail else answer, self.reply_at if latest else 0)
        if active or (self.error and self.question and not self.answer):
            message(True, self.question, self.sent_at)
        if active:
            message(False, nc._ui_text("Thinking..."), self.sent_at)
        elif self.error:
            message(False, self.error, max(self.sent_at, self.reply_at))
        self.cache = key, (blocks, total)
        return blocks, total

    def _draw_chat(self, blocks, total, left, right, bottom, height, row, size, s):
        nc = self.nc
        height = min(total, max(0, round(height)))
        if not height:
            if not blocks:
                self.scroll_max = self.scroll = 0
            self.scroll_drag = None
            return
        # Zero follows the newest reply. Otherwise keep the top of the page
        # anchored while a response arrives or the composer changes height.
        limit = total - height
        if self.scroll:
            self.scroll = max(0, min(limit, self.scroll + limit - self.scroll_max))
        self.scroll_max, self.scroll_step = limit, row
        offset = round(limit - self.scroll)
        top = bottom + height
        now = time.monotonic()
        nc.blf.clipping(nc.FONT_ID, left, bottom, right, top)
        nc.blf.enable(nc.FONT_ID, nc.blf.CLIPPING)
        try:
            for start, user, lines, stamp, extent in blocks:
                if start > offset + height:
                    break
                if start + len(lines) * row <= offset:
                    continue
                ease = 1 - (1 - min(1.0, (now - stamp) / CHAT_SECONDS)) ** 3
                y = top + offset - start - round((1 - ease) * 4 * s)
                x = right - extent - 7 * s if user else left
                if user:
                    low = max(bottom, y - len(lines) * row)
                    high = min(top, y)
                    fill = nc._blend_color((0.14, 0.23, 0.21, 1), ease)
                    if high > low:
                        nc._draw_rounded_rect(x - 7 * s, low, extent + 14 * s, high - low, 5 * s, fill)
                color = nc._blend_color(nc.TEXT_COLOR, ease)
                first = max(0, int((y - top) // row))
                for i in range(first, len(lines)):
                    if y - i * row <= bottom:
                        break
                    baseline = y - (i + 1) * row + (row - size) / 2 + s
                    nc._draw_text(lines[i], x, baseline, size, color)
        finally:
            nc.blf.disable(nc.FONT_ID, nc.blf.CLIPPING)
        if offset:
            _fade_history(nc, left, right, top, min(row * 0.85, height / 3, offset))
        if limit and height > row:
            thumb = max(14 * s, height * height / total)
            self.track_y, self.track_travel = bottom, height - thumb
            thumb_y = bottom + self.track_travel * self.scroll / limit
            self.controls["scroll"] = right, thumb_y, 9 * s, thumb
            nc._draw_rect(right + 4 * s, thumb_y, max(1, round(1.2 * s)), thumb, nc.MUTED_TEXT_COLOR)
        else:
            self.scroll_drag = None

    def draw(self, op, context, x, width, scale, left_bound, right_bound):
        nc = self.nc
        t = nc._ui_text
        region = context.region
        left, first_y, field_width, unit = op._search_field_rect
        pad = left - x
        if self.position:
            x = min(max(left_bound + 1, self.position[0]), right_bound - width - 1)
            first_y = self.position[1] - unit
            left = x + pad
        field_right, right = left + field_width, x + width - pad
        s = min(scale, width / 235, region.height / 198)
        self.draw_scale = scale
        row, size = max(1, nc._scaled(18, s)), max(8, nc._scaled(11, s))
        self.controls.clear()
        active = self.job is not None
        preedit = getattr(op, "_ime_preedit", "")
        value = op._query + preedit
        self.compact = not value.strip()
        model_label = _model_label(self.model) or t("Model")
        if len(self.models) > 1:
            model_label += "  ▾"
        model_font = nc._scaled(12, s)
        model_w = min(field_width * 0.42, nc._text_width(model_label, model_font) + 12 * s)
        query_size, text_offset = nc._input_text_metrics(value, 0, unit, scale)
        full_width = max(1, field_width - nc._scaled(41, scale))
        inline_width = max(1, full_width - model_w - 27 * s)
        expanded = "\n" in value or nc._text_width(value[-512:], query_size) > inline_width
        line_step = max(1, nc._scaled(19, scale))
        max_lines = max(1, min(3, int((region.height - 140 * s) / line_step)))
        lines = _wrap(nc, value[-512:], query_size, full_width)[-max_lines:] if expanded else [value]
        field_extra = (len(lines) - 1) * line_step + unit + nc._scaled(2, scale) if expanded else 0
        bar_h = 25 * s
        tree = self.native.source if self.preview else _tree(context)
        selected = [n for n in tree.nodes if n.select] if self.include and (self.plan or not self.compact) else []
        label = t("Use selection")
        if self.include:
            label = t("Selected: {count}").format(count=len(selected))
            if len(selected) == 1:
                node = selected[0]
                group = getattr(node, "node_tree", None)
                label += "  ·  " + (node.label or (group.name if group else ai_graph.title(node)))
        detail = self.answer
        if self.plan:
            names = {f"s{i}": ai_graph.title(n) for i, n in enumerate(selected, 1)}
            names.update({k: v["label"] for k, v in self.plan["ghosts"].items()})
            for a, out, b, inp in self.plan["routes"]:
                detail += f"\n{names.get(a, a)} · {ai_graph.socket_label(out)}  →  {names.get(b, b)} · {ai_graph.socket_label(inp)}"
        chat_row = max(1, nc._scaled(22, scale))
        chat_left, chat_right = left + 2 * s, right - 2 * s
        chat, total = self._chat_layout(detail, active, max(1, chat_right - chat_left), query_size, chat_row, s)
        header = bar_h + 5 * s
        examples = []
        if not chat and not self.compact:
            examples.append(("example", "Explain the selected nodes"))
            if sum(map(ai_graph.can_arrange, selected)) >= 2:
                examples.append(("align", ai_graph.LAYOUT_LABELS["AUTO"]))
            if tree.bl_idname == "GeometryNodeTree":
                examples.append(("build", "Create a random scale from 0.5 to 1.5 and connect it to Scale"))
        suggestions = len(examples)
        # Near the lower edge drop optional hints before moving the input anchor.
        suggestions = min(suggestions, max(0, int((first_y - field_extra - header - pad - 1) / row)))
        footer = 0 if self.compact else (header + suggestions * row if suggestions else bar_h)
        action_space = 25 * s if self.plan else 0
        needed = unit + field_extra + footer + 2 * pad + action_space
        # Keep the close control above the text, not in a full-height gutter.
        chat_inset = round(15 * s)
        capacity = min(15 * chat_row + chat_inset, region.height * 0.72, region.height - needed - 2)
        chat_height = max(0, min(total + chat_inset, capacity)) if chat else 0
        extra, body_h, chat_h = self._heights(field_extra, footer, chat_height)
        chat_h = max(0, min(round(chat_h), region.height - unit - round(extra) - body_h - 2 * pad - action_space - 2))
        # Clamp the whole floating console, including the external preview actions.
        first_y = min(max(first_y, pad + body_h + round(extra) + action_space + 1),
                      region.height - pad - unit - chat_h - 1)
        if self.position is not None:
            op._panel_x, op._search_y = x, first_y
        y = first_y - round(extra)
        field_h = unit + round(extra)
        base, top = y - pad - body_h, first_y + unit + pad + chat_h
        op._panel_rect = x, base, width, top - base
        op._search_field_rect = left, y, field_width, field_h
        if self.preview:
            self.native.draw(nc, context)
        radius = nc._scaled(5, scale)
        nc._draw_rounded_panel(x, base, width, top - base, radius, nc.PANEL_BACKGROUND)
        nc._draw_rounded_panel(*op._search_field_rect, max(4, radius - 1), nc.FIELD_BACKGROUND, nc.BORDER_COLOR)

        def button(key, text, rect, color=nc.TEXT_COLOR, align=False):
            self.controls[key] = rect
            bx, by, bw, bh = rect
            if key == self.hover and key != "send":
                color = ACCENT
            text = nc._clip_text(text, bw - 4 * s, size)
            if align:
                nc._draw_text_vcenter(text, bx + 2 * s, by, bh, size, color)
            elif key in {"apply", "cancel"}:
                # A common baseline avoids shifting labels with descenders (Apply).
                nc._draw_text(text, bx + (bw - nc._text_width(text, size)) / 2,
                              by + (bh - size) / 2 + s, size, color)
            else:
                nc._draw_centered_text(text, bx, by, bw, bh, size, color)

        self._draw_chat(chat, total, chat_left, chat_right, first_y + unit + round(6 * s),
                        chat_h - chat_inset, chat_row, query_size, s)
        if chat and chat_h >= chat_row and not active:
            button("clear", "×", (right - 12 * s, top - 17 * s, 16 * s, 16 * s), nc.MUTED_TEXT_COLOR)
        # Pin the first baseline and reveal subsequent lines above the moving toolbar.
        text_x = nc._draw_input_icon(left, first_y, unit, scale)
        baseline = first_y + text_offset
        caret_y = first_y
        caret_x = text_x
        for i, line in enumerate(lines):
            line_y = first_y - i * line_step
            if line_y < y:
                break
            room = inline_width if line_y - y < line_step else full_width
            indent = 0 if value else nc._scaled(9, scale)
            shown = nc._clip_text(line if value else t("Ask or describe nodes..."), room - indent, query_size)
            nc._draw_text(shown, text_x + indent, baseline - i * line_step, query_size,
                          nc.TEXT_COLOR if value else nc.SECONDARY_TEXT_COLOR)
            caret_y = line_y
            caret_x = text_x + (nc._text_width(shown, query_size) if value else 0)
        pixel = max(1, nc._scaled(1, scale))
        if preedit:
            length = min(caret_x - text_x, nc._text_width(preedit, query_size))
            underline = baseline + caret_y - first_y - nc._scaled(2, scale)
            nc._draw_rect(caret_x - length, underline, length, pixel, nc.SECONDARY_TEXT_COLOR)
        caret_x += nc._scaled(2, scale)
        if int(time.monotonic() * 2) % 2 == 0:
            nc._draw_rect(caret_x, caret_y + nc._scaled(5, scale), pixel,
                          unit - nc._scaled(10, scale), nc.TEXT_COLOR)
        op._ime_caret_rect = region.x + caret_x, region.y + caret_y, pixel, unit
        self._draw_tools(model_label, model_w, model_font, field_right, y, s,
                         bool(op._query.strip()) and not preedit)

        # Only expose rows after they fit inside the animated panel.
        if not self.compact and body_h >= bar_h:
            if active:
                nc._draw_text_vcenter(nc._clip_text(label, right - left, size), left, y - bar_h,
                                      bar_h, size, nc.MUTED_TEXT_COLOR)
            else:
                button("include", label + ("  ×" if self.include else ""),
                       (left, y - bar_h, right - left, bar_h), nc.MUTED_TEXT_COLOR, True)
            if suggestions:
                nc._draw_rect(left, y - bar_h, right - left, 1, nc.BORDER_COLOR)
                for i, (key, msg) in enumerate(examples):
                    if i < suggestions and body_h + 0.5 >= header + (i + 1) * row:
                        button(key, t(msg), (left, y - header - (i + 1) * row, right - left, row),
                               nc.TEXT_COLOR, True)
        if self.plan:
            by = base - 24 * s
            if self.preview:
                aw = max(44 * s, nc._text_width(t("Apply"), size) + 12 * s)
                cw = max(44 * s, nc._text_width(t("Cancel"), size) + 12 * s)
                button("apply", t("Apply"), (right - aw, by, aw, 22 * s), ACCENT)
                button("cancel", t("Cancel"), (right - aw - cw, by, cw, 22 * s))
                nodes, links = len(self.plan["ghosts"]), len(self.plan["routes"])
                if "layout" in self.plan:
                    action = t(ai_graph.LAYOUT_LABELS[self.plan["layout"]["mode"]])
                    caption = t("Preview: {action} ({count})").format(action=action, count=len(self.positions))
                elif nc._ui_language() == "en":
                    caption = f"Preview: {nodes} {'node' if nodes == 1 else 'nodes'}, {links} {'link' if links == 1 else 'links'}"
                else:
                    caption = t("Preview: {nodes} nodes, {links} links").format(nodes=nodes, links=links)
                nc._draw_text(
                    nc._clip_text(caption, right - left - aw - cw, size),
                    left,
                    by + (22 * s - size) / 2 + s,
                    size,
                    nc.MUTED_TEXT_COLOR,
                )
            else:
                button("preview", t("Preview"), (left, by, right - left, 22 * s), ACCENT, True)
        if self.menu:
            w = min(field_right - left, 160 * s)
            above = region.height - y - field_h
            upwards = y < 22 * s * len(self.models) + 3 * s and above > y
            h = min(22 * s, max(1, (above if upwards else y) - 3 * s) / len(self.models))
            menu_y = y + field_h if upwards else y - len(self.models) * h
            nc._draw_rounded_panel(
                field_right - w, menu_y, w, len(self.models) * h, 3 * s, nc.PANEL_BACKGROUND
            )
            for i, model in enumerate(self.models):
                button(
                    i,
                    _model_label(model),
                    (field_right - w, menu_y + (len(self.models) - i - 1) * h, w, h),
                    ACCENT if model == self.model else nc.TEXT_COLOR,
                )
        elif (
            self.hover in {"send", "stop", "clear"}
            and self.hover in self.controls
            and time.monotonic() - self.hover_since > 0.55
        ):
            tip = t({"send": "Send", "stop": "Stop", "clear": "Clear conversation"}[self.hover])
            tw = nc._text_width(tip, size) + 14 * s
            bx, by, bw, bh = self.controls[self.hover]
            ty = by - 22 * s if by + bh + 23 * s > region.height or self.hover == "send" else by + bh + 2 * s
            nc._draw_rounded_panel(bx + bw - tw, ty, tw, 20 * s, 4 * s, nc.PANEL_BACKGROUND)
            nc._draw_centered_text(tip, bx + bw - tw, ty, tw, 20 * s, size, nc.TEXT_COLOR)
