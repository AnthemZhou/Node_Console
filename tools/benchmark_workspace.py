"""Measure index, input and user operations in isolated small and asset-heavy projects."""
import cProfile
import io
import json
import os
from pathlib import Path
import pstats
import statistics
import sys
import tempfile
import time
from types import SimpleNamespace
from zipfile import ZipFile

import bpy

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
from test_search_upgrade import load


def measure(fn, n=1):
    samples = []
    for _ in range(n):
        start = time.perf_counter()
        fn()
        samples.append((time.perf_counter() - start) * 1000)
    return round(statistics.median(samples), 3)


def profile(fn):
    profiler = cProfile.Profile()
    profiler.runcall(fn)
    out = io.StringIO()
    pstats.Stats(profiler, stream=out).strip_dirs().sort_stats('cumtime').print_stats(25)
    return out.getvalue()


def benchmark(nc, context, assets):
    nc._save_asset_index(assets)
    rebuild = lambda: nc._rebuild_search_entries(context)
    search = lambda q: nc._search_entries(q, set())
    result = {'cold_ms': measure(rebuild), 'entries': len(nc.NODE_SEARCH_ENTRIES)}
    result['first_input_ms'] = measure(lambda: search('s'))
    result['first_pinyin_ms'] = measure(lambda: search('shili'))
    result['next_open_ms'] = measure(rebuild)
    result['next_pinyin_ms'] = measure(lambda: search('shili'))
    result['warm_ms'] = measure(rebuild, 11)
    result['repeat_ms'] = measure(lambda: search('shili'), 21)
    queries = ['s', 'sh', 'shi', 'shil', 'shili', '实例', '设置', 'nois', 'line', 'join', 'set position']
    def uncached(q):
        nc.SEARCH_QUERY_CACHE.clear()
        search(q)
    result['input_ms'] = {q: measure(lambda: uncached(q), 7) for q in queries}
    result['open_profile'] = profile(rebuild)
    result['input_profile'] = profile(lambda: [uncached(q) for q in queries])
    identifiers = iter(n.identifier for n in nc.NODE_SEARCH_ENTRIES)
    result['favorite_ms'] = measure(lambda: nc._save_favorites({next(identifiers)}), 5)
    result['after_save_ms'] = measure(rebuild)
    result['settings_bytes'] = nc._settings_path().stat().st_size
    result['cold_profile'] = profile(lambda: (nc._write_settings({'asset_index': assets}),
                                              nc._clear_search_caches(), rebuild()))
    return result


def main():
    assert Path(bpy.utils.user_resource('CONFIG')).resolve() == Path(os.environ['BLENDER_USER_CONFIG']).resolve()
    bpy.context.preferences.use_preferences_save = False
    args = sys.argv[sys.argv.index('--') + 1:]
    report = {'version': bpy.app.version_string}
    with tempfile.TemporaryDirectory() as directory:
        temp = Path(directory)
        root = ROOT
        if len(args) > 1:
            with ZipFile(args[1]) as archive:
                archive.extractall(temp)
            root = temp / 'Node_Console'
        tree = bpy.data.node_groups.new('Benchmark', 'GeometryNodeTree')
        context = SimpleNamespace(space_data=SimpleNamespace(edit_tree=tree, tree_type=tree.bl_idname),
                                  engine='BLENDER_EEVEE')
        try:
            for count in (0, 1000):
                nc = load('NCWorkspace' + str(count), root, temp / f'test-{count}.json')
                assets = []
                for i in range(count):
                    path = temp / f'library-{i // 50}.blend'
                    if i % 50 == 0:
                        path.touch()
                    assets.append(dict(path=str(path), name=f'Sample Asset {i}', tree_type=tree.bl_idname))
                row = report[str(count)] = benchmark(nc, context, assets)
                assert row['entries'] == report['0']['entries'] + count
                print(count, {k: v for k, v in row.items() if not k.endswith('profile')}, flush=True)
        finally:
            bpy.data.node_groups.remove(tree)
    Path(args[0]).write_text(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
