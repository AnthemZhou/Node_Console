"""Run with tools/run_isolated_blender.py; no remote inference or real preferences."""

import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import bpy

assert Path(bpy.utils.user_resource("CONFIG")).resolve() == Path(os.environ["BLENDER_USER_CONFIG"]).resolve()
bpy.context.preferences.use_preferences_save = False
ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "NCGraphTest", ROOT / "__init__.py", submodule_search_locations=[str(ROOT)]
)
nc = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = nc
spec.loader.exec_module(nc)
nc.register()
addon = bpy.context.preferences.addons.new()
addon.module = nc.ADDON_ID
prefs = addon.preferences
graph, client = nc.ai_graph, nc.ai_client


def rejects(fn, *args, **kwargs):
    try:
        fn(*args, **kwargs)
    except (ValueError, TypeError, KeyError, RuntimeError):
        return
    raise AssertionError(args)


def test_graph(kind, target, source, out, inp, props):
    tree = bpy.data.node_groups.new("test", kind)
    space = SimpleNamespace(edit_tree=tree, tree_type=kind, cursor_location=(200, 300))
    context = SimpleNamespace(space_data=space, engine="BLENDER_EEVEE")
    nc._rebuild_search_entries(context)
    allowed = graph.catalog(nc.NODE_SEARCH_ENTRIES)
    assert source in allowed, (source, len(allowed))
    node = tree.nodes.new(target)
    node.select = True
    tree.nodes.active = node
    selection = graph.selection(tree, True)
    assert graph.selection(tree, False) == {}
    before = graph.snapshot(tree, True)
    count = len(bpy.data.node_groups)
    response = {
        "answer": "连接",
        "nodes": [{"id": "n1", "type": source, **props}],
        "links": [["n1", out, "s1", inp]],
    }
    assert not graph.prepare(tree, selection, allowed, {"answer": "解释"})
    plan = graph.prepare(tree, selection, allowed, response)
    positions = nc.ai_preview.layout(tree, selection, plan, (0, 0), 1)
    assert len(bpy.data.node_groups) == count and len(tree.nodes) == 1 and not tree.links
    assert graph.snapshot(tree, True) == before
    assert positions["n1"][0] < node.location.x
    for invalid in [
        {"nodes": [{"id": "n1", "type": "ShaderNodeScript"}]},
        {"nodes": [{"id": "n1", "type": source, "settings": {"name": "overwrite"}}]},
        {"nodes": [{"id": "n1", "type": source, "inputs": {"bad": 0}}]},
        {"nodes": response["nodes"] * 2},
        {**response, "links": response["links"] * 2},
        {**response, "links": [["n1", out, "s1", "missing"]]},
        {**response, "python": "raise SystemExit"},
    ]:
        rejects(graph.prepare, tree, selection, allowed, invalid)
        assert graph.snapshot(tree, True) == before and len(bpy.data.node_groups) == count
    rejects(graph.apply, tree, selection, plan, {})
    assert graph.snapshot(tree, True) == before and len(tree.nodes) == 1
    graph.apply(tree, selection, plan, positions)
    assert len(tree.nodes) == 2 and len(tree.links) == 1
    assert tree.links[0].from_node.bl_idname == source and tree.links[0].to_socket.name == inp
    assert tree.nodes.active == tree.links[0].from_node
    rejects(graph.prepare, tree, selection, allowed, response)
    assert len(tree.links) == 1
    print("OK", kind, source, tree.links[0].from_socket.identifier, "->", target, inp, flush=True)
    if kind == "GeometryNodeTree":
        assert tree.nodes.active.inputs["Min"].default_value == 0.5
        tree.nodes.clear()
        n1, n2 = [tree.nodes.new("ShaderNodeMath") for i in range(2)]
        nodes = {"s1": n1, "s2": n2}
        links = [["s1", 0, "s2", 1]]
        rejects(graph.prepare, tree, nodes, allowed, {"links": links + [["s2", 0, "s1", 0]]})
        link_plan = graph.prepare(tree, nodes, allowed, {"links": links})
        graph.apply(tree, nodes, link_plan, {})
        assert tree.links[0].to_socket == n2.inputs[1]
    bpy.data.node_groups.remove(tree)


test_graph(
    "GeometryNodeTree",
    "GeometryNodeInstanceOnPoints",
    "FunctionNodeRandomValue",
    "Value",
    "Scale",
    {"settings": {"data_type": "FLOAT"}, "inputs": {"Min": 0.5, "Max": 1.5}},
)
test_graph(
    "ShaderNodeTree",
    "ShaderNodeBsdfPrincipled",
    "ShaderNodeMath",
    "Value",
    "Roughness",
    {"settings": {"operation": "ADD"}},
)
test_graph("CompositorNodeTree", "CompositorNodeBlur", "CompositorNodeRGB", 0, "Image", {})


def test_layout(kind, node_type):
    tree = bpy.data.node_groups.new("Layout", kind)
    a, b, c, untouched = [tree.nodes.new(node_type) for _ in range(4)]
    a.width, b.width, c.width = 100, 150, 200
    frame = tree.nodes.new("NodeFrame")
    frame.location = (-500, 200)
    a.parent = frame
    a.location, b.location, c.location = (0, 0), (100, -200), (1000, -950)
    untouched.parent = frame
    untouched.location = (-900, 80)
    reroute = tree.nodes.new("NodeReroute")
    tree.links.new(a.outputs[0], reroute.inputs[0])
    for n in tree.nodes:
        n.select = n != untouched
    tree.nodes.active = b
    selected = graph.selection(tree, True)
    original = {n.name: tuple(n.location) for n in tree.nodes}
    start = graph.layout_state(tree, selected)
    keys = [k for k, n in selected.items() if graph.can_arrange(n)]
    assert len(keys) == 3
    for mode in graph.LAYOUT_LABELS:
        layout = {"mode": mode}
        if mode in {"ROW", "COLUMN"}:
            layout["gap"] = 48
        plan = graph.prepare(tree, selected, (), {"layout": layout})
        pos = nc.ai_preview.layout(tree, selected, plan, (0, 0), 1)
        assert set(pos) == set(keys) and graph.layout_state(tree, selected) == start
        graph.apply(tree, selected, plan, pos)
        assert all(tuple(selected[key].location_absolute) == tuple(pos[key]) for key in keys)
        assert len(tree.links) == 1 and tree.nodes.active == b and graph.selection(tree, True) == selected
        assert all(tuple(n.location) == original[n.name] for n in (untouched, frame, reroute))
        if not mode.startswith("DISTRIBUTE"):
            assert tuple(b.location) == original[b.name]
        x, y = zip(*(tuple(n.location_absolute) for n in (a, b, c)))
        widths = [n.width for n in (a, b, c)]
        heights = [n.dimensions.y or n.height for n in (a, b, c)]
        if mode in {"ROW", "TOP", "AUTO"}:
            assert len(set(y)) == 1
        elif mode in {"COLUMN", "LEFT"}:
            assert len(set(x)) == 1
        elif mode in {"RIGHT", "CENTER_X"}:
            factor = 1 if mode == "RIGHT" else .5
            assert len({v + w * factor for v, w in zip(x, widths)}) == 1
        elif mode in {"BOTTOM", "CENTER_Y"}:
            factor = 1 if mode == "BOTTOM" else .5
            assert len({v - h * factor for v, h in zip(y, heights)}) == 1
        if mode in {"ROW", "DISTRIBUTE_X"}:
            gaps = [x[i+1] - x[i] - widths[i] for i in range(2)]
            assert gaps[0] == gaps[1] and (mode != "ROW" or gaps[0] == 48)
        if mode in {"COLUMN", "DISTRIBUTE_Y"}:
            gaps = [y[i] - y[i+1] - heights[i] for i in range(2)]
            assert gaps[0] == gaps[1] and (mode != "COLUMN" or gaps[0] == 48)
        for key in keys:
            selected[key].location = original[selected[key].name]
    for invalid in (None, {}, {"mode": "DELETE"}, {"mode": "ROW", "coordinates": []},
                    {"mode": "ROW", "gap": -1}, {"mode": "RIGHT", "gap": 12},
                    {"mode": "ROW", "gap": True}, {"mode": "ROW", "gap": float("nan")}):
        rejects(graph.prepare, tree, selected, (), {"layout": invalid})
    request = {"layout": {"mode": "LEFT"}}
    rejects(graph.prepare, tree, {}, (), request)
    rejects(graph.prepare, tree, {"s1": a, "s2": frame}, (), request)
    rejects(graph.prepare, tree, selected, (), dict(request, links=[["s1", 0, "s2", 0]]))
    rejects(graph.prepare, tree, selected, (node_type,), dict(request, nodes=[{"id": "n1", "type": node_type}]))
    rejects(graph.apply, tree, selected, plan, {**pos, keys[-1]: (float("inf"), 0)})
    assert graph.layout_state(tree, selected) == start
    bpy.data.node_groups.remove(tree)
    print("LAYOUT_OK", kind, len(graph.LAYOUT_LABELS))


for tree_type, node_type in (("GeometryNodeTree", "ShaderNodeMath"), ("ShaderNodeTree", "ShaderNodeMath"),
                             ("CompositorNodeTree", "CompositorNodeRGB")):
    test_layout(tree_type, node_type)

for mode, label in graph.LAYOUT_LABELS.items():
    for catalog in nc.UI_TEXT.values():
        assert nc.ai_console._local_layout(nc, catalog.get(label, label)) == mode
assert not nc.ai_console._local_layout(nc, "不要对齐节点，只解释一下")
assert not nc.ai_console._local_layout(nc, "How do I align nodes?")
assert not prefs.ai_enabled
prefs.accept_beta_updates = True
assert not prefs.ai_enabled
prefs.ai_enabled = True
assert nc._load_settings()["ai_enabled"]
prefs.ai_enabled = False
assert not nc._load_settings()["ai_enabled"] and prefs.accept_beta_updates
prefs.ai_enabled = True
assert client.destination(prefs) == ("OPENAI", client.DEFAULT_URL)
prefs.ai_key = "fake-session-key"
assert "fake-session-key" not in json.dumps(nc._load_settings())
prefs.ai_enabled = False
prefs.ai_enabled = True
assert prefs.ai_provider == "OPENAI" and prefs.ai_key == "fake-session-key"
for provider in ("CLAUDE", "DEEPSEEK"):
    prefs.ai_provider = provider
    assert not prefs.ai_key and client.destination(prefs) == (provider, client.ENDPOINTS[provider])
    assert nc.ai_console.Assistant(nc).model == client.MODEL_DEFAULTS[provider]
    prefs.ai_key = provider + "-test-key"
    assert prefs.ai_key == provider + "-test-key"
    rejects(client.request_data, client.DEFAULT_URL, "test", "model", "test", {}, [], provider=provider)
prefs.ai_provider = "CUSTOM"
assert not prefs.ai_key
prefs.ai_endpoint = "https://first.invalid/v1/chat/completions"
prefs.ai_key = "custom-test-key"
prefs.ai_endpoint = "https://example.invalid/v1/chat/completions"
assert not prefs.ai_key
rejects(client.request_data, prefs.ai_endpoint, "", "model", "question", {}, [])
prefs.ai_provider = "OPENAI"
assert prefs.ai_key == "fake-session-key" and client.destination(prefs) == ("OPENAI", client.DEFAULT_URL)
rejects(client.request_data, "http://example.invalid", "test", "model", "question", {}, [])
rejects(client.request_data, client.DEFAULT_URL, "test", "model", "x" * 4097, {}, [])
assert client.models(" demo, test, demo ") == ("demo", "test")
server = """
from http.server import HTTPServer,BaseHTTPRequestHandler
import json
class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        data=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        assert '节点' in data['messages'][-1]['content']
        reply=json.dumps({'answer':'回答'})
        if self.path == "/v1/messages":
            assert self.headers.get("x-api-key")=="fake-session-key" and self.headers.get("anthropic-version")
            assert not self.headers.get("Authorization") and "response_format" not in data
            assert data["system"] and data["max_tokens"] and data["messages"][0]["role"]=="user"
            result={"content":[{"type":"thinking","thinking":"unused"},{"type":"text","text":reply}]}
        else:
            assert self.headers.get("Authorization")=="Bearer fake-session-key"
            assert data["messages"][0]["role"]=="system" and data["response_format"]["type"]=="json_object"
            result={'choices':[{'message':{'content':reply}}]}
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(result).encode())
httpd=HTTPServer(('127.0.0.1',0),Handler)
print(httpd.server_port,flush=True)
for i in range(4):
    httpd.handle_request()
"""
exe = "python.exe" if os.name == "nt" else f"python{sys.version_info.major}.{sys.version_info.minor}"
proc = subprocess.Popen([str(Path(sys.prefix) / "bin" / exe), "-I", "-c", server], stdout=subprocess.PIPE)
try:
    port = int(proc.stdout.readline())
    local = f"http://127.0.0.1:{port}"
    for provider, endpoint in {**client.ENDPOINTS, "CUSTOM": local + "/v1/chat/completions"}.items():
        req = client.request_data(
            endpoint, "fake-session-key", client.MODEL_DEFAULTS[provider] or "demo",
            "节点", {"large": "x" * 100000}, [("question", "reply")], provider=provider,
        )
        assert req["url"] == endpoint
        req["url"] = local + client.urlsplit(endpoint).path
        job = client.RequestJob(req)
        start = time.monotonic()
        try:
            while (result := job.poll()) is None:
                assert time.monotonic() - start < 12
                time.sleep(0.01)
            assert result == {"result": {"answer": "回答"}}, result
        finally:
            job.cancel()
    cancel = client.RequestJob(req)
    cancel.cancel()
    assert cancel.proc.poll() is not None
finally:
    if proc.poll() is None:
        proc.kill()
    proc.wait()
nc.unregister()
print("AI_GRAPH_AND_CLIENT_OK", bpy.app.version_string)
