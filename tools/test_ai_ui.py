"""Isolated Blender GPU, input and preview smoke test with a fake model."""

import importlib.util
import json
import os
import sys
import traceback
from pathlib import Path
from types import SimpleNamespace

import bpy

assert Path(bpy.utils.user_resource("CONFIG")).resolve() == Path(os.environ["BLENDER_USER_CONFIG"]).resolve()
out = Path(sys.argv[sys.argv.index("--") + 1])
out.mkdir(exist_ok=True)
bpy.context.preferences.use_preferences_save = False
bpy.context.preferences.view.show_splash = False
bpy.context.preferences.view.language = "zh_HANS"
bpy.context.preferences.view.use_translate_interface = True
root = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "NCAITest", root / "__init__.py", submodule_search_locations=[str(root)]
)
nc = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = nc
spec.loader.exec_module(nc)
adapter = importlib.import_module(nc.__name__ + ".ime_input.adapter")
Composition = importlib.import_module(nc.__name__ + ".ime_input.session").Composition


class Input(Composition):
    def sync(self, query):
        pass

    def caret(self, *args):
        pass

    def reacquire(self):
        return True


requests = []


class Job:
    def __init__(self, request):
        requests.append(request)
        message = json.loads(request["data"]["messages"][-1]["content"])
        if len(requests) == 4:
            assert len(message["context"]["selected"]) == 2
            assert len(request["data"]["messages"]) == 2, "A local command leaked into model history"
            assert "layout" in request["data"]["messages"][0]["content"]
        elif len(requests) > 2:
            assert not message["context"]["selected"] and not message["context"]["links"]
        else:
            assert message["context"]["selected"]["s1"]["type"] == "GeometryNodeInstanceOnPoints"
        assert "FunctionNodeRandomValue" in message["context"]["available"]

    def poll(self):
        if len(requests) == 4:
            return {"result": {"answer": "Preview a row.", "layout": {"mode": "ROW", "gap": 80}}}
        if len(requests) == 1:
            return {"result": {"answer": "实例化于点上，将实例放置在输入的每个点上。"}}
        if len(requests) > 2:
            return {
                "result": {"answer": "新建随机值。", "nodes": [{"id": "n1", "type": "FunctionNodeRandomValue"}]}
            }
        return {
            "result": {
                "answer": "用「随机值」控制每个实例的缩放，范围为 0.5 到 1.5。原有连线不变。",
                "nodes": [
                    {
                        "id": "n1",
                        "type": "FunctionNodeRandomValue",
                        "settings": {"data_type": "FLOAT"},
                        "inputs": {"Min": 0.5, "Max": 1.5},
                    }
                ],
                "links": [["n1", "Value", "s1", "Scale"]],
            }
        }

    def cancel(self):
        pass


nc.ai_client.RequestJob = Job
nc.ai_console.bpy = SimpleNamespace(app=SimpleNamespace(online_access=True))
nc.IME_UNINSTALL = adapter.install(nc, None, lambda *args, **kwargs: None, session_factory=Input)
nc.register()
addon = bpy.context.preferences.addons.new()
addon.module = nc.ADDON_ID
addon.preferences.ai_key = "mock"
addon.preferences.ai_models = "gpt-5,local"
area = max(bpy.context.screen.areas, key=lambda a: a.width * a.height)
area.type = "NODE_EDITOR"
area.ui_type = "GeometryNodeTree"
tree = bpy.data.node_groups.new("Node Console AI", "GeometryNodeTree")
area.spaces.active.pin = True
area.spaces.active.node_tree = tree
node = tree.nodes.new("GeometryNodeInstanceOnPoints")
node.select = True
node.location = (-180, 120)
tree.nodes.active = node
window = bpy.context.window_manager.windows[0]


def steps():
    r = bpy.context.region
    bpy.ops.ed.undo_push(message="Before AI")

    def click(key):
        x, y, w, h = ui.controls[key]
        px, py = int(r.x + x + w / 2), int(r.y + y + h / 2)
        click_at(px, py)

    def click_at(px, py, shift=False):
        for kind, value in [("MOUSEMOVE", "NOTHING"), ("LEFTMOUSE", "PRESS"), ("LEFTMOUSE", "RELEASE")]:
            window.event_simulate(type=kind, value=value, x=px, y=py, shift=shift)

    def on_canvas(x, y):
        scale = bpy.context.preferences.system.ui_scale
        px, py = r.view2d.view_to_region(x * scale, y * scale, clip=False)
        return r.x + px, r.y + py

    def capture(name):
        bpy.ops.screen.screenshot(filepath=str(out / (name + ".png")), check_existing=False)

    def check_empty():
        x, _, w, h = op._search_field_rect
        assert ui.enabled and ui.switch[0] > x + w
        assert not {"include", "example", "build", "align"} & ui.controls.keys()
        assert op._panel_rect[3] == h + 2 * nc._scaled(nc.PANEL_PADDING, ui.draw_scale)
        assert ui.controls["send"][2:] == (h, h)

    window.event_simulate(
        type="MOUSEMOVE", value="NOTHING", x=int(r.x + r.width * 0.81), y=int(r.y + r.height * 0.75)
    )
    yield 0.25
    assert not addon.preferences.ai_enabled
    addon.preferences.ai_expanded = True
    bpy.ops.node.node_console("INVOKE_DEFAULT")
    yield 0.35
    op = nc.ACTIVE_CONSOLE_OPERATOR
    assert op._assistant is None
    standard_width = op._search_field_rect[2]
    op._ime_session.receive(4, "实例")
    yield 0.3
    assert op._query == "实例" and op._results and not requests
    capture("ai-disabled")
    op._finish(bpy.context, {"CANCELLED"})
    yield 0.2
    addon.preferences.ai_enabled = True
    addon.preferences.ai_expanded = False
    bpy.ops.node.node_console("INVOKE_DEFAULT")
    yield 0.4
    op = nc.ACTIVE_CONSOLE_OPERATOR
    ui = op._assistant
    assert standard_width == op._search_field_rect[2] + nc._scaled(nc.ai_console.SWITCH_SPACE, nc._ui_scale())
    op._ime_session.receive(4, "实例")
    yield 0.3
    assert op._query == "实例" and not requests
    capture("search")
    original_caret = op._ime_caret_rect
    start = ui.switch
    initial_field = op._search_field_rect
    assert start[0] > op._search_field_rect[0] + op._search_field_rect[2]
    click("switch")
    yield 0.5
    assert not requests and op._query == "实例" and op._ime_caret_rect == original_caret
    assert ui.hover != "switch"
    op._ime_session.receive(4, "")
    yield 0.45
    check_empty()
    assert ui.switch == start and op._search_field_rect == initial_field
    capture("ai-short")
    short_height = op._search_field_rect[3]
    click("model")
    yield 0.25
    click(0)
    yield 0.25
    assert not ui.menu and not requests
    check_empty()
    frames = []
    draw = ui.draw

    def record(*args):
        draw(*args)
        field = op._search_field_rect
        frames.append((field[3], op._panel_rect[3], field[1] + field[3], field[2]))

    ui.draw = record
    op._ime_session.receive(4, "实例")
    yield 0.4
    assert ui.switch == start and op._search_field_rect == initial_field
    capture("ai-single")
    frames.clear()
    draft = "Create a random scale from 0.5 to 1.5 and connect it to Scale"
    op._ime_session.receive(4, draft)
    yield 0.45
    capture("ai-long")
    assert "include" in ui.controls and ui.switch == start
    for index in (0, 1):
        heights = [f[index] for f in frames]
        assert len(set(heights)) > 2 and heights == sorted(heights), heights
    assert all(f[2:] == (initial_field[1] + short_height, initial_field[2]) for f in frames)
    print("EXPAND", list(dict.fromkeys(frames)), flush=True)
    ui.draw = draw
    assert op._search_field_rect[3] > short_height
    assert ui.controls["send"][1] == ui.controls["model"][1]
    assert op._ime_caret_rect[1] - r.y > ui.controls["send"][1] + ui.controls["send"][3]
    click_at(*on_canvas(-300, 170))
    yield 0.25
    assert not node.select and ui.enabled and op._query == draft
    click_at(*on_canvas(-110, 110))
    yield 0.25
    assert node.select and ui.enabled and op._query == draft
    click("model")
    yield 0.25
    click(1)
    yield 0.25
    assert ui.model == "local" and not requests
    click("example")
    yield 0.25
    click("send")
    yield 0.6
    assert len(requests) == 1 and ui.answer and not ui.plan and not tree.links
    assert not op._query and "clear" in ui.controls
    assert requests[0]["data"]["model"] == "local"
    op._ime_session.receive(2, "suo fang")
    yield 0.2
    click("send")
    yield 0.2
    assert len(requests) == 1
    op._ime_session.receive(4, "让每个实例在 0.5 到 1.5 倍之间随机缩放")
    yield 0.3
    click("send")
    yield 0.65
    assert ui.preview and not tree.links and len(tree.nodes) == 1 and ui.timer, ui.error
    assert len(ui.history) == 2 and ui.controls["clear"][1] > op._search_field_rect[1]
    assert area.spaces.active.edit_tree == ui.native.tree != tree
    assert ui.native.tree.nodes.active.bl_idname == "FunctionNodeRandomValue"
    assert ui.native.tree.nodes.active.select and len(ui.native.tree.links) == 1
    assert ui.native.tree.nodes.active.dimensions.y > 0
    capture("preview")
    panel_right = op._panel_rect[0] + op._panel_rect[2] + r.x
    assert not any(side.type == "UI" and side.width > 1 and side.x < panel_right for side in area.regions)
    click("cancel")
    yield 0.3
    assert not ui.preview and not tree.links and len(tree.nodes) == 1
    assert area.spaces.active.edit_tree == tree
    assert not ui.timer, "Idle preview timer still running"
    click("switch")
    yield 0.35
    assert not op._query and not ui.enabled
    click("switch")
    yield 0.4
    click("preview")
    yield 0.3
    bpy.context.preferences.view.language = "en_US"
    yield 0.3
    capture("preview-en")
    bpy.context.preferences.view.language = "zh_HANS"
    yield 0.3
    window.event_simulate(type="RET", value="PRESS")
    window.event_simulate(type="RET", value="RELEASE")
    yield 0.4
    assert len(tree.nodes) == 2 and tree.links[0].to_socket.name == "Scale" and not ui.timer
    assert tree.nodes.active.select and tree.nodes.active.bl_idname == "FunctionNodeRandomValue"
    assert nc.ACTIVE_CONSOLE_OPERATOR is None
    capture("applied")
    assert len(requests) == 2
    bpy.ops.ed.undo()
    yield 0.3
    restored = bpy.data.node_groups.get("Node Console AI")
    assert restored and len(restored.nodes) == 1 and not restored.links
    for n in restored.nodes:
        n.select = False
    bpy.ops.node.node_console("INVOKE_DEFAULT")
    yield 0.4
    op = nc.ACTIVE_CONSOLE_OPERATOR
    ui = op._assistant
    assert not ui.enabled and len(requests) == 2
    click("switch")
    yield 0.45
    op._ime_session.receive(4, "生成一个随机值")
    yield 0.25
    click("send")
    yield 0.7
    assert ui.preview and len(requests) == 3 and len(restored.nodes) == 1, ui.error
    scale = bpy.context.preferences.system.ui_scale
    vx, vy = r.view2d.view_to_region(*(v * scale for v in ui.positions["n1"]), clip=False)
    px, py, pw, ph = op._panel_rect
    assert not (px <= vx <= px + pw and py <= vy <= py + ph)
    other = restored.nodes.new("ShaderNodeMath")
    other.location = (-415, 120)
    other.select = False
    first = restored.nodes[0]
    op._ime_session.receive(4, "保留这段输入")
    yield 0.35
    assert not ui.preview and not ui.plan and area.spaces.active.edit_tree == restored
    click_at(*on_canvas(-350, 110))
    yield 0.35
    assert other.select and not first.select and not ui.plan and not ui.preview, (other.select, first.select, ui.preview)
    click_at(*on_canvas(-110, 110), shift=True)
    yield 0.35
    assert first.select and other.select and op._query == "保留这段输入" and ui.enabled
    click_at(*on_canvas(-275, 200))
    yield 0.25
    assert not first.select and not other.select
    for kind, val, point in [
        ("MOUSEMOVE", "NOTHING", (-470, 160)),
        ("LEFTMOUSE", "PRESS", (-470, 160)),
        ("MOUSEMOVE", "NOTHING", (-445, 150)),
        ("MOUSEMOVE", "NOTHING", (-100, 50)),
        ("LEFTMOUSE", "RELEASE", (-100, 50)),
    ]:
        tx, ty = on_canvas(*point)
        window.event_simulate(type=kind, value=val, x=tx, y=ty)
        yield 0.1
    yield 0.35
    assert first.select and other.select and ui.enabled and nc.ACTIVE_CONSOLE_OPERATOR == op
    op._ime_session.receive(4, "继续输入中文")
    yield 0.3
    assert op._query == "继续输入中文" and len(requests) == 3
    click("switch")
    yield 0.35
    assert op._query == "继续输入中文" and not ui.enabled
    bpy.context.preferences.view.language = "en_US"
    addon.preferences.console_width = 375
    ui.models = ("gpt-5",)
    ui.model = ui.models[0]
    op._ime_session.receive(4, "")
    ui.clear()
    yield 0.3
    capture("en-search")
    start, initial_field = ui.switch, op._search_field_rect
    click("switch")
    yield 0.55
    capture("en-single")
    assert ui.switch == start and op._search_field_rect == initial_field
    check_empty()
    assert "model" not in ui.controls
    op._ime_session.receive(4, "Short")
    yield 0.3
    assert "include" in ui.controls
    sx = ui.controls["send"][0]
    op._ime_session.receive(
        4,
        draft
        + " Make each instance slightly larger in the center and keep the original connections unchanged.",
    )
    yield 0.4
    capture("en-three")
    assert ui.controls["send"][0] == sx and op._search_field_rect[3] > short_height * 2
    assert op._ime_caret_rect[1] - r.y > ui.controls["send"][1] + ui.controls["send"][3]
    draw = ui.draw
    frames.clear()
    ui.draw = record
    op._ime_session.receive(4, "")
    yield 0.45
    ui.draw = draw
    for index in (0, 1):
        heights = [f[index] for f in frames]
        assert len(set(heights)) > 2 and heights == sorted(heights, reverse=True), heights
    print("COLLAPSE", list(dict.fromkeys(frames)), flush=True)
    check_empty()
    assert ui.switch == start and op._search_field_rect == initial_field
    x, y, w, h = initial_field
    mx, my = int(x + r.x + 20), int(y + r.y + h / 2)
    dx = 1 if x < r.width / 2 else -1
    dy = 1 if y < r.height / 2 else -1
    for kind, value, offset in (("LEFTMOUSE", "PRESS", 0), ("MOUSEMOVE", "NOTHING", 110),
                                ("LEFTMOUSE", "RELEASE", 110)):
        window.event_simulate(type=kind, value=value, x=mx+dx*offset, y=my+dy*offset)
        yield 0.12
    assert ui.drag is None and op._search_field_rect == (x+dx*110, y+dy*110, w, h), op._search_field_rect
    assert len(requests) == 3
    op._finish(bpy.context, {"CANCELLED"})
    # Long transcripts stay local and scroll from the latest message.
    ui.history.extend((f"Test question {i}", f"Answer {i}") for i in range(10))
    ui.history.extend([
        ("上一条消息是什么意思？", "当前节点树中没有选中的节点。请先选择 Instance on Points，"
         "再添加随机缩放。原有连线保持不变。"),
        ("让每个实例在 0.5 到 1.5 倍之间随机缩放。", "用 Random Value 控制每个实例的缩放。"
         "将最小值设为 0.5，最大值设为 1.5。\n把输出连接到 Scale 输入。"),
    ])
    bpy.ops.node.node_console("INVOKE_DEFAULT")
    yield 0.4
    op = nc.ACTIVE_CONSOLE_OPERATOR
    ui = op._assistant
    click("switch")
    yield 0.45
    assert len(ui.history) == 12 and ui.scroll == 0
    capture("scrollback")
    px, py, pw, ph = op._panel_rect
    panel = op._panel_rect
    assert "scroll" in ui.controls and ui.scroll_max > 2 * ui.scroll_step
    assert ui.scroll_step == nc._scaled(22, ui.draw_scale)
    assert ph > 11 * ui.scroll_step
    font = nc._input_text_metrics("测试", 0, 40, ui.draw_scale)[0]
    prefix = "当前节点树中没有选中的节点。请先选择 Instance on Points"
    wrapped = nc.ai_console._wrap(nc, prefix + "，再继续。\n\n", font, nc._text_width(prefix, font))
    assert wrapped[1].startswith("Points，") and wrapped[-2:] == ["", ""], wrapped
    assert ui.cache[0][6] == font

    def scroll(kind, delta=0, x=px+20):
        return ui.modal(op, bpy.context, SimpleNamespace(
            type=kind, value="PRESS", mouse_region_x=x, mouse_region_y=py+ph-20,
            mouse_y=py+ph+80, mouse_prev_y=py+ph+80+delta))
    assert scroll("TRACKPADPAN", 8, px-15) == {"PASS_THROUGH"} and ui.scroll == 0
    scroll("WHEELUPMOUSE")
    yield 0.2
    assert ui.scroll == ui.scroll_step and len(requests) == 3
    scroll("TRACKPADPAN")
    assert ui.scroll == ui.scroll_step
    scroll("TRACKPADPAN", 7)
    assert ui.scroll == ui.scroll_step + 7
    scroll("TRACKPADPAN", 100000)
    scroll("TRACKPADPAN", -3)
    assert ui.scroll == ui.scroll_max - 3
    scroll("WHEELUPMOUSE")
    yield 0.2
    assert ui.scroll == ui.scroll_max and op._panel_rect == panel
    capture("scroll-top")
    # A reply arriving while the reader is away from the bottom stays below.
    ui.history.append(("新消息", "New answer " * 20))
    yield 0.35
    assert ui.scroll == ui.scroll_max
    tx, ty, tw, th = ui.controls["scroll"]
    for kind, value, pos in (("LEFTMOUSE", "PRESS", ty + th/2), ("MOUSEMOVE", "NOTHING", py),
                             ("LEFTMOUSE", "RELEASE", py)):
        ui.modal(op, bpy.context, SimpleNamespace(type=kind, value=value, mouse_region_x=tx+tw/2,
                                                 mouse_region_y=pos))
    yield 0.25
    assert ui.scroll == 0 and ui.scroll_drag is None and op._panel_rect == panel
    scroll("WHEELDOWNMOUSE")
    assert ui.scroll == 0
    scroll("MOUSEPAN", 13)
    yield 0.2
    capture("scroll-partial")
    assert ui.scroll == 13 and op._scroll_remainder == 0
    click("clear")
    yield 0.4
    assert not ui.history and "clear" not in ui.controls and ui.scroll_max == 0

    # Exact layout commands work offline; previews never rearrange the source.
    first, second = restored.nodes
    first.location, second.location = (110, -100), (-280, 130)
    first.select = second.select = True
    restored.nodes.active = first
    initial = [tuple(n.location) for n in restored.nodes]
    bpy.ops.ed.undo_push(message="Before layout")
    nc.ai_console.bpy.app.online_access = False
    op._ime_session.receive(4, "对齐节点")
    yield 0.4
    assert "align" in ui.controls
    click("align")
    yield 0.25
    assert op._query == "Align selected nodes"
    click("send")
    yield 0.45
    assert ui.preview and len(requests) == 3 and not ui.history, ui.error
    assert len(ui.native.highlighted) == 2 and not ui.native.created
    assert len({n.location.y for n in ui.native.highlighted}) == 1
    assert [tuple(n.location) for n in restored.nodes] == initial
    capture("align-local")
    click("cancel")
    yield 0.35
    assert not ui.preview and [tuple(n.location) for n in restored.nodes] == initial
    second.location.x += 40
    click("preview")
    yield 0.3
    assert not ui.plan and not ui.preview and ui.error
    second.location = initial[1]
    nc.ai_console.bpy.app.online_access = True
    op._ime_session.receive(4, "Arrange these nodes in a row with a gap of 80")
    yield 0.35
    click("send")
    yield 0.65
    assert ui.preview and len(requests) == 4, ui.error
    targets = [tuple(n.location) for n in ui.native.tree.nodes]
    assert targets[0][0] - targets[1][0] - second.width == 80
    window.event_simulate(type="RET", value="PRESS")
    window.event_simulate(type="RET", value="RELEASE")
    yield 0.35
    assert nc.ACTIVE_CONSOLE_OPERATOR is None and not ui.timer
    assert [tuple(n.location) for n in restored.nodes] == targets
    bpy.ops.ed.undo()
    yield 0.35
    restored = bpy.data.node_groups["Node Console AI"]
    assert [tuple(n.location) for n in restored.nodes] == initial
    bpy.ops.node.node_console("INVOKE_DEFAULT")
    yield 0.35
    op = nc.ACTIVE_CONSOLE_OPERATOR
    ui = op._assistant
    click("switch")
    yield 0.4
    op._ime_session.receive(4, "左对齐")
    yield 0.35
    click("send")
    yield 0.4
    assert ui.preview and len(requests) == 4, ui.error
    addon.preferences.ai_enabled = False
    yield 0.3
    assert nc.ACTIVE_CONSOLE_OPERATOR is None and not ui.preview and not ui.timer
    assert area.spaces.active.edit_tree == restored and [tuple(n.location) for n in restored.nodes] == initial
    print("AI_OPT_IN_AND_ALIGNMENT_OK", flush=True)
    yield 0.3
    yield from native_checks()
    print("AI_UI_OK", bpy.app.version_string, flush=True)


def native_checks():
    space = area.spaces.active
    space.pin = False
    bpy.context.active_object.active_material = bpy.data.materials.new("Preview test")
    bpy.context.scene.compositing_node_group = bpy.data.node_groups.new("Preview test", "CompositorNodeTree")
    for kind, node_type in (("ShaderNodeTree", "ShaderNodeMath"), ("CompositorNodeTree", "CompositorNodeRGB")):
        area.ui_type = kind
        yield 0.4
        original = space.edit_tree
        count = (len(original.nodes), len(bpy.data.materials), len(bpy.data.node_groups), len(space.path))
        plan = nc.ai_graph.prepare(original, {}, {node_type}, {"nodes": [{"id": "n1", "type": node_type}]})
        preview = nc.ai_preview.NativePreview(bpy.context, original, {}, plan, {"n1": (-200, 100)})
        yield 0.45
        assert space.edit_tree == preview.tree and preview.tree.nodes.active.bl_idname == node_type
        assert preview.created[0].dimensions.y > 0 and len(original.nodes) == count[0]
        assert preview.close in bpy.app.handlers.save_pre
        if kind == "ShaderNodeTree":
            preview.close()
        else:
            saved = out / "preview-save-test.blend"
            assert not saved.exists()
            bpy.ops.wm.save_as_mainfile(filepath=str(saved), copy=True)
            with bpy.data.libraries.load(str(saved)) as (data, _):
                assert not any(n.startswith("Node Console Preview") for n in data.node_groups)
                assert not any(n.startswith("Node Console Preview") for n in data.materials)
            print("SAVE_CLEAN", flush=True)
        yield 0.35
        assert preview.close not in bpy.app.handlers.save_pre
        assert space.edit_tree == original
        assert count == (len(original.nodes), len(bpy.data.materials), len(bpy.data.node_groups), len(space.path))
        print("NATIVE_PREVIEW_OK", kind, flush=True)


sequence = steps()


def tick():
    region = next(r for r in area.regions if r.type == "WINDOW")
    try:
        with bpy.context.temp_override(window=window, area=area, region=region):
            return next(sequence)
    except StopIteration:
        pass
    except Exception:  # noqa: BLE001 - capture timer errors before quitting the isolated process
        traceback.print_exc()
        (out / "error.txt").write_text(traceback.format_exc())
    finally:
        if nc.ACTIVE_CONSOLE_OPERATOR:
            area.tag_redraw()
    nc.unregister()
    bpy.ops.wm.quit_blender()


bpy.app.timers.register(tick, first_interval=1.7)
