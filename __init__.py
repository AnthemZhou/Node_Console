from __future__ import annotations

import ast
import ctypes
import ctypes.util
import hashlib
import importlib
import json
import math
import re
import sys
import time
from copy import deepcopy
from dataclasses import dataclass, field, replace
from functools import cached_property, lru_cache
from pathlib import Path

import blf
import bpy
import gpu
from bpy.props import BoolProperty, EnumProperty, FloatProperty, StringProperty
from bpy.types import AddonPreferences, Operator, SpaceNodeEditor
from gpu_extras.batch import batch_for_shader

# Blender may reload only this file when an installed add-on is re-enabled.
for _child_name in ("addon_reloader", "addon_updater", "search_language", "ui_translations", "node_registry", "native_search", "pinyin_search", "node_menu_search", "json_store", "ime_input",
                    "ai_client", "ai_graph", "ai_preview", "ai_console"):
    if _child_name in globals():
        importlib.reload(globals()[_child_name])
from . import addon_reloader, addon_updater, node_registry, json_store
from . import native_search, node_menu_search, search_language, pinyin_search
from . import ui_translations
from . import ai_client, ai_graph, ai_preview, ai_console


ADDON_VERSION = "1.7.1"


bl_info = {
    "name": "Node Console",
    "author": "Anthem",
    "version": (1, 7, 1),
    "blender": (5, 1, 2),
    "location": "Node Editor > Shift A",
    "description": "Language-independent custom node launcher with favorite boosting.",
    "category": "Node",
}


ADDON_ID = __name__
KEYMAP_ITEMS = []
NODE_CONSOLE_KEYMAP_NAME = "Node Generic"
NODE_CONSOLE_KEYMAP_SPACE_TYPE = "NODE_EDITOR"
NODE_CONSOLE_LEGACY_KEYMAP_IDNAMES = {"node_console.invoke_from_window"}
KEYMAP_REFRESH_PENDING = False
NODE_SEARCH_ENTRIES: list["NodeSearchEntry"] = []
SNIPPET_ENTRY_BY_ID: dict[str, dict] = {}
ACTIVE_CONSOLE_OPERATOR = None
ACTIVE_SNIPPET_DIALOG = None
IME_UNINSTALL = None
PREFERENCES_LOADING = False
MENU_ENTRY_CACHE: dict[str, list[tuple[str, str, str, str, tuple[tuple[str, str], ...]]]] = {}
SEARCH_INDEX_MEMORY_KEYS: set[str] = set()
SEARCH_INDEX_ENTRY_CACHE: dict[tuple, tuple] = {}
TRANSLATION_LABEL_CACHE: dict[tuple[str, str | None], str] = {}
NODE_CLASS_CACHE: tuple[tuple, list[type]] | None = None
BACKGROUND_ASSET_INDEX = None
UPDATE_JOB = None
UPDATE_STATUS = {"state": "idle"}
UPDATE_RELEASES = []
UPDATE_ENUM_CACHE = {}
UPDATE_LAST_SELECTION = "NONE"
OTHER_RELEASES = "OTHER_VERSIONS"
RELEASES_PAGE_URL = "https://github.com/AnthemZhou/Node_Console/releases"
GPU_UNIFORM_SHADER = None
TEXT_WIDTH_CACHE: dict[tuple[str, int], float] = {}
SETTINGS_STORE = json_store.JsonStore(indent=None)
SNIPPETS_STORE = json_store.JsonStore()
SNIPPET_SEARCH_CACHE = {}

FONT_ID = 0
MAX_RESULTS = 12
PANEL_WIDTH = 400
PANEL_MIN_WIDTH = 250
PANEL_MAX_WIDTH = 720
SEARCH_HEIGHT = 23
ROW_HEIGHT = 26
PANEL_PADDING = 8
CONTEXT_MENU_WIDTH = 143
CONTEXT_MENU_ROW_HEIGHT = 26
CONTEXT_MENU_TEXT_Y_OFFSET = 1
PANEL_BACKGROUND = (0.055, 0.055, 0.058, 1.0)
FIELD_BACKGROUND = (0.055, 0.055, 0.058, 1.0)
BORDER_COLOR = (0.24, 0.24, 0.25, 0.92)
HIGHLIGHT_COLOR = (0.25, 0.25, 0.25, 1.0)
HIGHLIGHT_BORDER_COLOR = (0.27, 0.27, 0.27, 0.9)
CONTEXT_MENU_DIM_COLOR = (0.055, 0.055, 0.058, 0.83)
TEXT_COLOR = (0.88, 0.88, 0.9, 1.0)
MUTED_TEXT_COLOR = (0.62, 0.62, 0.64, 1.0)
SECONDARY_TEXT_COLOR = (0.54, 0.54, 0.56, 1.0)
NODE_TYPE_COLORS = {
    "attribute": (0.12, 0.17, 0.36, 1.0),
    "input": (0.56, 0.23, 0.34, 1.0),
    "color": (0.44, 0.46, 0.15, 1.0),
    "output": (0.20, 0.20, 0.20, 1.0),
    "converter": (0.21, 0.43, 0.58, 1.0),
    "texture": (0.48, 0.27, 0.11, 1.0),
    "geometry": (0.19, 0.50, 0.41, 1.0),
    "shader": (0.17, 0.40, 0.17, 1.0),
    "script": (0.08, 0.24, 0.24, 1.0),
    "vector": (0.28, 0.27, 0.58, 1.0),
    "compositor_filter": (0.36, 0.22, 0.48, 1.0),
    "compositor_mask": (0.46, 0.24, 0.24, 1.0),
    "compositor_distort": (0.28, 0.52, 0.52, 1.0),
    "special_output": (0.34, 0.16, 0.22, 1.0),
    "closure": (0.43, 0.45, 0.15, 1.0),
    "for_each": (0.16, 0.32, 0.55, 1.0),
    "simulation": (0.46, 0.24, 0.50, 1.0),
    "none": (0.24, 0.34, 0.18, 1.0),
}
CATEGORY_COLOR_FALLBACK = NODE_TYPE_COLORS["none"]
GEOMETRY_COLOR_KEYS = {"geometry", "mesh", "curve", "point", "points", "volume", "instances", "instance", "hair", "grease", "pencil", "grease pencil"}
CONVERTER_COLOR_KEYS = {"math", "utilities", "converter", "rotation"}
VECTOR_COLOR_KEYS = {"vector", "uv"}
COMPOSITOR_CATEGORY_ZH = {
    "camera & lens effects": "摄像机 & 镜头效果",
    "color": "颜色",
    "creative": "创意",
    "distort": "畸变",
    "filter": "滤镜",
    "keying": "抠像",
    "mask": "蒙版",
    "matte": "蒙版",
    "tracking": "追踪",
    "transform": "变换",
    "utilities": "实用工具",
    "layout": "布局",
}
NODE_COLOR_TAG_TYPES = {
    "ATTRIBUTE": "attribute",
    "INPUT": "input",
    "COLOR": "color",
    "OUTPUT": "output",
    "CONVERTER": "converter",
    "TEXTURE": "texture",
    "GEOMETRY": "geometry",
    "VECTOR": "vector",
    "SHADER": "shader",
    "SCRIPT": "script",
    "FILTER": "compositor_filter",
    "MATTE": "compositor_mask",
    "DISTORT": "compositor_distort",
    "NONE": "none",
}
NODE_TREE_GROUPS = (
    ("GeometryNodeTree", "Geometry Nodes"),
    ("ShaderNodeTree", "Shader Nodes"),
    ("CompositorNodeTree", "Compositor Nodes"),
    ("", "Uncategorized"),
)
SETTINGS_FILENAME = "node_console_settings.json"
SNIPPETS_FILENAME = "node_console_snippets.json"
BUNDLED_CACHE_FILENAME = "node_console_builtin_cache.json"
SNIPPET_SCHEMA_VERSION = 1

SNIPPET_CATEGORY_ITEMS = (
    ("INPUT", "Input", "Input-style snippets"),
    ("OUTPUT", "Output", "Output-style snippets"),
    ("GEOMETRY", "Geometry", "Geometry snippets"),
    ("SHADER", "Shader", "Shader snippets"),
    ("COLOR", "Color", "Color snippets"),
    ("CONVERTER", "Converter", "Converter snippets"),
    ("VECTOR", "Vector", "Vector snippets"),
    ("TEXTURE", "Texture", "Texture snippets"),
    ("FILTER", "Filter", "Filter snippets"),
    ("MASK", "Mask", "Mask snippets"),
    ("DISTORT", "Distort", "Distort snippets"),
    ("UTILITY", "Utility", "Utility snippets"),
    ("LAYOUT", "Layout", "Layout snippets"),
    ("NONE", "None", "Uncategorized snippets"),
)
SNIPPET_CATEGORY_ITEMS_BY_TREE = {
    "GeometryNodeTree": (
        ("INPUT", "Input", "Input-style snippets"),
        ("OUTPUT", "Output", "Output-style snippets"),
        ("GEOMETRY", "Geometry", "Geometry snippets"),
        ("COLOR", "Color", "Color snippets"),
        ("CONVERTER", "Converter", "Converter snippets"),
        ("VECTOR", "Vector", "Vector snippets"),
        ("TEXTURE", "Texture", "Texture snippets"),
        ("UTILITY", "Utility", "Utility snippets"),
        ("LAYOUT", "Layout", "Layout snippets"),
        ("NONE", "None", "Uncategorized snippets"),
    ),
    "ShaderNodeTree": (
        ("INPUT", "Input", "Input-style snippets"),
        ("OUTPUT", "Output", "Output-style snippets"),
        ("SHADER", "Shader", "Shader snippets"),
        ("COLOR", "Color", "Color snippets"),
        ("CONVERTER", "Converter", "Converter snippets"),
        ("VECTOR", "Vector", "Vector snippets"),
        ("TEXTURE", "Texture", "Texture snippets"),
        ("UTILITY", "Utility", "Utility snippets"),
        ("LAYOUT", "Layout", "Layout snippets"),
        ("NONE", "None", "Uncategorized snippets"),
    ),
    "CompositorNodeTree": (
        ("INPUT", "Input", "Input-style snippets"),
        ("OUTPUT", "Output", "Output-style snippets"),
        ("COLOR", "Color", "Color snippets"),
        ("CONVERTER", "Converter", "Converter snippets"),
        ("VECTOR", "Vector", "Vector snippets"),
        ("TEXTURE", "Texture", "Texture snippets"),
        ("FILTER", "Filter", "Filter snippets"),
        ("MASK", "Mask", "Mask snippets"),
        ("DISTORT", "Distort", "Distort snippets"),
        ("UTILITY", "Utility", "Utility snippets"),
        ("LAYOUT", "Layout", "Layout snippets"),
        ("NONE", "None", "Uncategorized snippets"),
    ),
}

# Keep enum strings alive and numeric values stable across filtered editor lists.
SNIPPET_CATEGORY_ENUM_ITEMS = tuple((*item, index) for index, item in enumerate(SNIPPET_CATEGORY_ITEMS))
SNIPPET_CATEGORY_ENUM_BY_TREE = {
    tree_id: tuple(item for item in SNIPPET_CATEGORY_ENUM_ITEMS if item[0] in {row[0] for row in rows})
    for tree_id, rows in SNIPPET_CATEGORY_ITEMS_BY_TREE.items()
}
SNIPPET_CATEGORY_NONE = (SNIPPET_CATEGORY_ENUM_ITEMS[-1],)

SOCIAL_LINK_LABELS = {
    "en": ("Bilibili:", "Xiaohongshu:", "Feishu:", "Technical Dictionary"),
    "zh": ("B站:", "小红书:", "飞书:", "飞书技术字典"),
    "ja": ("Bilibili:", "Xiaohongshu:", "Feishu:", "技術リファレンス"),
    "ko": ("Bilibili:", "Xiaohongshu:", "Feishu:", "기술 자료실"),
    "ru": ("Bilibili:", "Xiaohongshu:", "Feishu:", "Технический справочник"),
    "es": ("Bilibili:", "Xiaohongshu:", "Feishu:", "Diccionario técnico"),
}

UI_TEXT_ZH = {
    "Search nodes...": "搜索节点...",
    "No results found": "没有找到结果",
    "Add Favorite": "添加收藏",
    "Remove Favorite": "移除收藏",
    "Add Shortcut": "添加快捷节点",
    "Remove Shortcut": "删除快捷节点",
    "Search Result Display": "搜索结果显示",
    "Node Language": "节点语言",
    "Multilingual node search": "多语言节点搜索",
    "Preferences layout cleanup": "偏好设置布局整理",
    "Chinese and pinyin ranking alignment": "中文与拼音排序对齐",
    "English-only node search": "英文单语节点搜索",
    "Search after IME confirmation": "输入法确认后搜索",
    "Preferences display fixes": "偏好设置显示修复",
    "Blender 5.3 node support": "Blender 5.3 节点支持",
    "Enable Chinese Fuzzy Match": "启用中文模糊检索",
    "May slightly slow live search": "可能会略微降低实时搜索速度",
    "Show Cached Asset Nodes": "显示用户自定义的缓存资产节点",
    "Category Color Display": "类目颜色显示",
    "Color Line": "颜色竖线",
    "Color Block": "颜色底块",
    "Off": "关闭",
    "Cached Assets": "已缓存资产",
    "Console Size": "搜索窗口大小",
    "Console Width": "搜索窗口宽度",
    "Reset Width": "恢复默认宽度",
    "Shortcut conflict": "快捷键冲突",
    "Current shortcut temporarily overrides": "当前快捷键会临时覆盖",
    "Original shortcut restores after Node Console uses a non-conflicting shortcut.": "当 Node Console 改为不冲突的快捷键后，原快捷键会自动恢复。",
    "Refresh Asset Index": "刷新资产索引",
    "Shortcut": "快捷键",
    "Command": "Command",
    "Favorites": "收藏",
    "No favorite nodes": "没有收藏节点",
    "Shortcuts": "快捷节点",
    "No node shortcuts": "没有快捷节点",
    "Could not save shortcut; settings were not changed": "无法保存快捷节点，设置未更改",
    "Geometry Nodes": "几何节点",
    "Shader Nodes": "材质节点",
    "Compositor Nodes": "合成节点",
    "Uncategorized": "未分类",
    "Name": "名称",
    "Category": "类目",
    "Snippet Node": "组合点",
    "Snippet Nodes": "组合点",
    "No snippet nodes": "没有组合点",
    "Save Snippet Node": "保存组合点",
    "Remove Snippet Node": "删除组合点",
    "Snippet Node Name": "组合点名称",
    "Snippet Node Category": "组合点类目",
    "nodes": "节点",
    "links": "连线",
    "Open Search Shortcut": "打开搜索快捷键",
    "Save Snippet Node Shortcut": "保存组合点快捷键",
    "Snippet Library File": "组合点库文件",
    "Snippet Libraries": "组合点库",
    "Default Library": "默认库",
    "Active": "启用",
    "Name is required": "必须输入名称",
    "Select nodes to save as a snippet": "请选择要保存为组合点的节点",
    "This snippet already exists": "这个组合点已经保存过",
    "Could not save snippet library": "无法保存组合点库",
    "Existing snippet": "已有组合点",
    "Input": "输入",
    "Output": "输出",
    "Geometry": "几何",
    "Shader": "着色器",
    "Color": "颜色",
    "Converter": "转换器",
    "Vector": "矢量",
    "Texture": "纹理",
    "Filter": "滤镜",
    "Mask": "蒙版",
    "Distort": "畸变",
    "Utility": "实用工具",
    "Layout": "布局",
    "None": "无",
    "Update": "更新",
    "Check for Updates": "检查更新",
    "Accept Beta Versions": "接受 Beta 测试版本",
    "Install Selected Version": "安装所选版本",
    "Available Versions": "可用版本",
    "Other Versions": "其他版本",
    "Open all releases on GitHub": "在 GitHub 查看所有版本",
    "Stable": "稳定版",
    "Current": "当前版本",
    "Installed": "当前",
    "Older Stable": "旧正式版",
    "Online updates and shortcut sorting": "在线更新与拖动排序",
    "Updates without restarting": "免重启更新",
    "Search caching and safer saves": "搜索缓存与安全保存",
    "Highlight the first search match": "输入后首项高亮",
    "Smoother shortcut dragging": "快捷节点拖动优化",
    "Mac Chinese input": "Mac 中文输入",
    "Windows Chinese input and Beta updates": "Windows 中文输入与 Beta 更新",
    "Compact version picker": "精简版本选择界面",
    "Snippet categories and update layout": "组合点分类与更新布局",
    "Faster shortcut saving": "快捷节点保存提速",
    "Faster first search": "首次搜索提速",
    "Search ranking and Chinese input speed": "搜索排序与中文响应优化",
    "Native search result alignment": "原生搜索结果对齐",
    "Faster opening and search input": "首次打开与输入提速",
    "See release notes": "详见更新说明",
    "Currently installed; check for updates to refresh the list": "当前已安装；检查更新以刷新版本列表",
    "Check for updates first": "请先检查更新",
    "Select a version to install": "请选择要安装的版本",
    "No compatible releases found": "没有可用的安装版本",
    "Beta versions may be unstable": "Beta 测试版可能不稳定",
    "This will install an older version": "即将回退至旧版本",
    "Older versions may restore the old update interface": "回退后可能恢复旧版更新界面",
    "A local backup will be kept": "安装前将保留本地备份",
    "Release changed; check for updates again": "版本信息已变化，请重新检查更新",
    "Selection changed; confirm the version again": "版本选择已变化，请重新确认",
    "Install": "安装",
    "Checking GitHub...": "正在检查 GitHub…",
    "Downloading update...": "正在下载更新…",
    "Finish the current node operation to update": "完成当前节点操作后自动更新",
    "Activating update...": "正在启用新版…",
    "Updated and active": "更新完成，已生效",
    "Update activation failed; previous version restored": "新版启用失败，已恢复原版本",
    "Could not restore the add-on; restart Blender and check the backup": "插件恢复失败，请重启 Blender 并检查备份",
    "Already up to date": "已是最新版本",
    "Restart Blender to activate": "重启 Blender 后生效",
    "Enable Allow Online Access in Blender Preferences > System": "请在 Blender 偏好设置 > 系统中允许在线访问",
    "GitHub connection failed; try again later": "连接 GitHub 失败，请稍后重试",
    "GitHub request limit reached; try again later": "GitHub 请求次数受限，请稍后重试",
    "No published release found": "未找到已发布的版本",
    "Release has no matching installation ZIP": "该版本没有对应的插件安装包",
    "Invalid release information": "版本信息不符合预期",
    "Invalid installation package; nothing replaced": "安装包校验失败，未替换插件",
    "This update requires a newer Blender": "此更新需要更高版本的 Blender",
    "Cannot update a source checkout; install the release ZIP first": "源码工程不自动替换，请先安装正式版 ZIP",
    "Installation path is not safe to replace": "当前安装路径不适合自动替换",
    "Cannot write the installation folder": "无法写入插件安装目录",
    "Update conflicts with a custom data file": "更新与自定义数据文件冲突，已停止",
    "Update failed; previous files retained": "更新失败，已保留原文件",
    "Installed files changed; restart Blender before updating": "安装文件已变化，请重启 Blender 后再更新",
}

UI_TEXT = ui_translations.catalogs(UI_TEXT_ZH)
UI_TEXT_ZH = UI_TEXT["zh"]
TRANSLATIONS = ui_translations.blender_catalog(UI_TEXT)


@dataclass(frozen=True)
class NodeSearchEntry:
    identifier: str
    category: str
    english: str
    chinese: str  # Historical storage key for the selected secondary language.
    label: str
    description: str
    kind: str
    node_type: str = ""
    asset_path: str = ""
    asset_name: str = ""
    asset_color_tag: str = ""
    search_text: str = ""
    leaf_pinyin_compact: str = ""
    leaf_pinyin_boundaries: tuple[int, ...] = ()
    leaf_pinyin_initials: str = ""
    root_pinyin_compact: str = ""
    root_pinyin_boundaries: tuple[int, ...] = ()
    root_pinyin_initials: str = ""
    settings: tuple[tuple[str, str], ...] = ()
    aliases: tuple[str, ...] = ()
    menu_paths: tuple[tuple[str, str, float], ...] = ()
    native_hidden: bool = False
    language: str = field(default_factory=lambda: _search_language())

    @cached_property
    def _native_item_cache(self):
        return {}

    def _native_items(self, language):
        cached = self._native_item_cache.get(language)
        if cached is not None:
            return cached
        paths = self.menu_paths
        # Many asset names are identical across languages. Use the same
        # prepared item only if the complete menu paths also match.
        if language == 1 and 0 in self._native_item_cache and (
                all(row[0] == row[1] for row in paths) if paths else self.english == self.chinese):
            items = self._native_item_cache[0]
            self._native_item_cache[1] = items
            return items
        if not paths:
            separator = " " + native_search.ARROW + " "
            english = separator.join((self.category, self.english)).replace(" > ", separator)
            chinese = (english if self.english == self.chinese else
                       separator.join((self.category, self.chinese)).replace(" > ", separator))
            paths = ((english, chinese, 0.0),)
        if len(paths) == 1 and language != 2:
            names = ((paths[0][language], paths[0][2]),)
        else:
            columns = (0, 1) if language == 2 else (language,)
            names = dict.fromkeys((row[column], row[2])
                                  for row in paths for column in columns)
        items = tuple(native_search.Item(node_registry.search_key(text, self.language), weight,
                                        data=self, source_text=text) for text, weight in names)
        self._native_item_cache[language] = items
        return items

    @cached_property
    def _match_data(self):
        return _prepare_match_data(self)

    @cached_property
    def _language_profile(self):
        return search_language.profile(self.chinese.split(" > ")[-1], self.language)

    @cached_property
    def _extension_data(self):
        english = _normalize(self.english)
        chinese = english if self.chinese == self.english else _normalize(self.chinese)
        aliases = tuple(_normalize(alias) for alias in self.aliases)
        leaves = []
        for text, normalized in ((self.english, english), (self.chinese, chinese)):
            if " > " in text:
                parts = [part for part in text.split(" > ") if part.strip()]
                normalized = _normalize(parts[-1]) if parts else ""
            leaves.append(normalized.replace(" ", ""))
        leaves.extend(alias.replace(" ", "") for alias in aliases)
        profiles = []
        if self.language == "zh_HANS":
            profiles.extend(_pinyin_profile(alias) for alias in self.aliases)
            if not self.chinese.isascii():
                parts = [_normalize(part) for part in self.chinese.split(" > ") if part.strip()]
                profiles.extend(_alternate_pinyin_profiles(" ".join(parts[-1:])))
                profiles.extend(_alternate_pinyin_profiles(" ".join(parts[:-1])))
        return english, chinese, aliases, tuple(leaves), profiles

    def __post_init__(self):
        if self.language != "zh_HANS" or self.leaf_pinyin_compact or self.root_pinyin_compact:
            return
        chinese_parts = [_normalize(part) for part in self.chinese.split(" > ") if part.strip()]
        leaf_compact, leaf_boundaries, leaf_initials, _leaf_text = _pinyin_profile_for_parts(chinese_parts[-1:])
        root_compact, root_boundaries, root_initials, _root_text = _pinyin_profile_for_parts(chinese_parts[:-1])
        object.__setattr__(self, "leaf_pinyin_compact", leaf_compact)
        object.__setattr__(self, "leaf_pinyin_boundaries", leaf_boundaries)
        object.__setattr__(self, "leaf_pinyin_initials", leaf_initials)
        object.__setattr__(self, "root_pinyin_compact", root_compact)
        object.__setattr__(self, "root_pinyin_boundaries", root_boundaries)
        object.__setattr__(self, "root_pinyin_initials", root_initials)


NODE_ENTRY_BY_ID: dict[str, NodeSearchEntry] = {}
SEARCH_QUERY_ENTRIES = ()
SEARCH_QUERY_ITEMS = None
SEARCH_QUERY_CACHE = {}
SEARCH_PINYIN_INDEX = None


def _clear_search_caches():
    global NODE_CLASS_CACHE, SEARCH_QUERY_ENTRIES, SEARCH_QUERY_ITEMS, SEARCH_PINYIN_INDEX
    MENU_ENTRY_CACHE.clear()
    TRANSLATION_LABEL_CACHE.clear()
    SNIPPET_SEARCH_CACHE.clear()
    SEARCH_INDEX_ENTRY_CACHE.clear()
    SEARCH_INDEX_MEMORY_KEYS.clear()
    _asset_snapshot.cache_clear()
    _asset_digest.cache_clear()
    NODE_CLASS_CACHE = None
    SEARCH_QUERY_ENTRIES = ()
    SEARCH_QUERY_ITEMS = None
    SEARCH_PINYIN_INDEX = None
    SEARCH_QUERY_CACHE.clear()
    node_registry.clear()
    _normalize.cache_clear()
    _search_words.cache_clear()
    native_search.clear()
    search_language.clear()
    _asset_catalog_paths.cache_clear()


def _safe_identifier(prefix: str, *parts: str) -> str:
    text = "_".join(part for part in parts if part)
    text = re.sub(r"[^A-Za-z0-9_]+", "_", text).strip("_")
    return f"{prefix}_{text[:80]}"


@lru_cache(maxsize=8192)
def _normalize(text: str) -> str:
    return " ".join(re.sub(r"[^\w\u4e00-\u9fff]+", " ", text.lower()).replace("_", " ").split())


def _camel_words(text: str) -> str:
    text = re.sub(r"(Node|Shader|Function|Geometry|Compositor|Texture)", " ", text)
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text)
    return _normalize(text)


def _compact(text: str) -> str:
    return _normalize(text).replace(" ", "")


PINYIN_TEXT_CACHE: dict[str, str] = {}
PINYIN_PROFILE_CACHE: dict[str, tuple[str, tuple[int, ...], str, str]] = {}
PINYIN_SEQUENCE_CACHE: dict[str, bool] = {}
PINYIN_PHRASE_TABLE = {
    "着色器": "zhuo se qi",
    "着色": "zhuo se",
    "附着": "fu zhuo",
    "恢复": "hui fu",
    "长度": "chang du",
    "重采样": "chong cai yang",
    "重命名": "chong ming ming",
    "过滤": "guo lv",
    "频率": "pin lv",
    "重新": "chong xin",
    "重定时": "chong ding shi",
    "重复": "chong fu",
    "行列式": "hang lie shi",
    "栅格": "zha ge",
    "泊松": "bo song",
    "山格": "shan ge",
    "框": "kuang",
    "校正": "jiao zheng",
    "曝光": "bao guang",
    "滤镜": "lv jing",
    "眩光": "xuan guang",
    "创意": "chuang yi",
    "蒙版": "meng ban",
    "色差": "se cha",
    "暗角": "an jiao",
    "传感器噪点": "chuan gan qi zao dian",
}
PINYIN_TRANSFORM_READY: bool | None = None
PINYIN_CF = None
PINYIN_MANDARIN_LATIN = None
PINYIN_STRIP_MARKS = None
PINYIN_CHAR_TABLE = {'三': 'san',
 '上': 'shang',
 '下': 'xia',
 '不': 'bu',
 '与': 'yu',
 '世': 'shi',
 '个': 'ge',
 '中': 'zhong',
 '串': 'chuan',
 '临': 'lin',
 '为': 'wei',
 '义': 'yi',
 '乒': 'ping',
 '乓': 'pang',
 '乘': 'cheng',
 '二': 'er',
 '于': 'yu',
 '云': 'yun',
 '五': 'wu',
 '交': 'jiao',
 '产': 'chan',
 '亮': 'liang',
 '件': 'jian',
 '伊': 'yi',
 '传': 'chuan',
 '估': 'gu',
 '伽': 'jia',
 '位': 'wei',
 '体': 'ti',
 '何': 'he',
 '余': 'yu',
 '例': 'li',
 '信': 'xin',
 '修': 'xiu',
 '倍': 'bei',
 '倒': 'dao',
 '值': 'zhi',
 '倾': 'qing',
 '偏': 'pian',
 '偶': 'ou',
 '储': 'chu',
 '像': 'xiang',
 '元': 'yuan',
 '充': 'chong',
 '光': 'guang',
 '入': 'ru',
 '公': 'gong',
 '具': 'ju',
 '内': 'nei',
 '再': 'zai',
 '减': 'jian',
 '几': 'ji',
 '凸': 'tu',
 '凹': 'ao',
 '出': 'chu',
 '分': 'fen',
 '切': 'qie',
 '列': 'lie',
 '删': 'shan',
 '到': 'dao',
 '制': 'zhi',
 '前': 'qian',
 '剪': 'jian',
 '功': 'gong',
 '加': 'jia',
 '动': 'dong',
 '包': 'bao',
 '化': 'hua',
 '匹': 'pi',
 '区': 'qu',
 '半': 'ban',
 '单': 'dan',
 '卡': 'ka',
 '卷': 'juan',
 '厚': 'hou',
 '原': 'yuan',
 '去': 'qu',
 '参': 'can',
 '叉': 'cha',
 '双': 'shuang',
 '反': 'fan',
 '发': 'fa',
 '取': 'qu',
 '变': 'bian',
 '叠': 'die',
 '口': 'kou',
 '号': 'hao',
 '合': 'he',
 '名': 'ming',
 '后': 'hou',
 '向': 'xiang',
 '否': 'fou',
 '含': 'han',
 '启': 'qi',
 '吸': 'xi',
 '告': 'gao',
 '周': 'zhou',
 '命': 'ming',
 '和': 'he',
 '哈': 'ha',
 '喜': 'xi',
 '器': 'qi',
 '噪': 'zao',
 '四': 'si',
 '围': 'wei',
 '图': 'tu',
 '圆': 'yuan',
 '在': 'zai',
 '场': 'chang',
 '均': 'jun',
 '坐': 'zuo',
 '块': 'kuai',
 '坦': 'tan',
 '型': 'xing',
 '域': 'yu',
 '塞': 'sai',
 '填': 'tian',
 '境': 'jing',
 '墙': 'qiang',
 '壳': 'ke',
 '处': 'chu',
 '复': 'fu',
 '大': 'da',
 '天': 'tian',
 '头': 'tou',
 '夹': 'jia',
 '奇': 'qi',
 '始': 'shi',
 '子': 'zi',
 '字': 'zi',
 '存': 'cun',
 '孤': 'gu',
 '定': 'ding',
 '实': 'shi',
 '宽': 'kuan',
 '密': 'mi',
 '对': 'dui',
 '导': 'dao',
 '射': 'she',
 '小': 'xiao',
 '尔': 'er',
 '尖': 'jian',
 '层': 'ceng',
 '屏': 'ping',
 '展': 'zhan',
 '属': 'shu',
 '岛': 'dao',
 '工': 'gong',
 '差': 'cha',
 '已': 'yi',
 '布': 'bu',
 '希': 'xi',
 '帧': 'zhen',
 '幕': 'mu',
 '平': 'ping',
 '年': 'nian',
 '并': 'bing',
 '幻': 'huan',
 '序': 'xu',
 '库': 'ku',
 '底': 'di',
 '度': 'du',
 '开': 'kai',
 '异': 'yi',
 '式': 'shi',
 '引': 'yin',
 '弦': 'xian',
 '弧': 'hu',
 '形': 'xing',
 '彩': 'cai',
 '影': 'ying',
 '径': 'jing',
 '循': 'xun',
 '快': 'kuai',
 '性': 'xing',
 '息': 'xi',
 '感': 'gan',
 '成': 'cheng',
 '或': 'huo',
 '截': 'jie',
 '户': 'hu',
 '所': 'suo',
 '扑': 'pu',
 '找': 'zhao',
 '投': 'tou',
 '抗': 'kang',
 '折': 'zhe',
 '抠': 'kou',
 '拆': 'chai',
 '拉': 'la',
 '拐': 'guai',
 '拓': 'ta',
 '择': 'ze',
 '拼': 'pin',
 '指': 'zhi',
 '按': 'an',
 '挤': 'ji',
 '捆': 'kun',
 '捉': 'zhuo',
 '捕': 'bu',
 '换': 'huan',
 '据': 'ju',
 '捷': 'jie',
 '排': 'pai',
 '接': 'jie',
 '控': 'kong',
 '描': 'miao',
 '插': 'cha',
 '搜': 'sou',
 '摄': 'she',
 '操': 'cao',
 '收': 'shou',
 '放': 'fang',
 '效': 'xiao',
 '散': 'san',
 '数': 'shu',
 '整': 'zheng',
 '文': 'wen',
 '斑': 'ban',
 '斜': 'xie',
 '断': 'duan',
 '斯': 'si',
 '方': 'fang',
 '旋': 'xuan',
 '旧': 'jiu',
 '时': 'shi',
 '明': 'ming',
 '星': 'xing',
 '映': 'ying',
 '是': 'shi',
 '显': 'xian',
 '普': 'pu',
 '景': 'jing',
 '暗': 'an',
 '曝': 'pu',
 '曲': 'qu',
 '替': 'ti',
 '最': 'zui',
 '朝': 'chao',
 '期': 'qi',
 '木': 'mu',
 '本': 'ben',
 '机': 'ji',
 '权': 'quan',
 '材': 'cai',
 '束': 'shu',
 '条': 'tiao',
 '板': 'ban',
 '极': 'ji',
 '果': 'guo',
 '柄': 'bing',
 '染': 'ran',
 '柔': 'rou',
 '查': 'cha',
 '柱': 'zhu',
 '栅': 'zha',
 '标': 'biao',
 '校': 'xiao',
 '样': 'yang',
 '根': 'gen',
 '格': 'ge',
 '框': 'kuang',
 '桑': 'sang',
 '梯': 'ti',
 '棋': 'qi',
 '棱': 'leng',
 '椭': 'tuo',
 '模': 'mo',
 '次': 'ci',
 '欢': 'huan',
 '欧': 'ou',
 '正': 'zheng',
 '殊': 'shu',
 '段': 'duan',
 '每': 'mei',
 '比': 'bi',
 '毛': 'mao',
 '氏': 'shi',
 '沃': 'wo',
 '沿': 'yan',
 '法': 'fa',
 '波': 'bo',
 '泽': 'ze',
 '活': 'huo',
 '流': 'liu',
 '测': 'ce',
 '浪': 'lang',
 '浮': 'fu',
 '涅': 'nie',
 '淡': 'dan',
 '深': 'shen',
 '混': 'hun',
 '渐': 'jian',
 '温': 'wen',
 '渲': 'xuan',
 '游': 'you',
 '溢': 'yi',
 '滑': 'hua',
 '滤': 'lu',
 '漫': 'man',
 '火': 'huo',
 '灯': 'deng',
 '点': 'dian',
 '烘': 'hong',
 '焙': 'bei',
 '焦': 'jiao',
 '焰': 'yan',
 '片': 'pian',
 '版': 'ban',
 '物': 'wu',
 '特': 'te',
 '率': 'lu',
 '玛': 'ma',
 '环': 'huan',
 '现': 'xian',
 '玻': 'bo',
 '球': 'qiu',
 '理': 'li',
 '瑕': 'xia',
 '璃': 'li',
 '生': 'sheng',
 '用': 'yong',
 '画': 'hua',
 '界': 'jie',
 '畸': 'ji',
 '疵': 'ci',
 '白': 'bai',
 '的': 'de',
 '盘': 'pan',
 '目': 'mu',
 '直': 'zhi',
 '相': 'xiang',
 '真': 'zhen',
 '着': 'zhe',
 '矢': 'shi',
 '矩': 'ju',
 '短': 'duan',
 '石': 'shi',
 '砖': 'zhuan',
 '示': 'shi',
 '离': 'li',
 '秒': 'miao',
 '积': 'ji',
 '称': 'cheng',
 '移': 'yi',
 '程': 'cheng',
 '稳': 'wen',
 '空': 'kong',
 '窗': 'chuang',
 '立': 'li',
 '端': 'duan',
 '笔': 'bi',
 '符': 'fu',
 '等': 'deng',
 '简': 'jian',
 '算': 'suan',
 '类': 'lei',
 '粒': 'li',
 '精': 'jing',
 '糊': 'hu',
 '系': 'xi',
 '素': 'su',
 '索': 'suo',
 '累': 'lei',
 '絮': 'xu',
 '约': 'yue',
 '级': 'ji',
 '纬': 'wei',
 '纹': 'wen',
 '线': 'xian',
 '组': 'zu',
 '细': 'xi',
 '经': 'jing',
 '结': 'jie',
 '绝': 'jue',
 '统': 'tong',
 '维': 'wei',
 '编': 'bian',
 '缘': 'yuan',
 '缩': 'suo',
 '网': 'wang',
 '罗': 'luo',
 '罩': 'zhao',
 '置': 'zhi',
 '翻': 'fan',
 '胀': 'zhang',
 '背': 'bei',
 '能': 'neng',
 '脚': 'jiao',
 '腐': 'fu',
 '膨': 'peng',
 '自': 'zi',
 '至': 'zhi',
 '舍': 'she',
 '色': 'se',
 '节': 'jie',
 '范': 'fan',
 '获': 'huo',
 '菜': 'cai',
 '菲': 'fei',
 '蔽': 'bi',
 '蕴': 'yun',
 '藏': 'cang',
 '蚀': 'shi',
 '蜡': 'la',
 '螺': 'luo',
 '行': 'xing',
 '衡': 'heng',
 '表': 'biao',
 '衰': 'shuai',
 '裁': 'cai',
 '规': 'gui',
 '视': 'shi',
 '览': 'lan',
 '角': 'jiao',
 '解': 'jie',
 '警': 'jing',
 '计': 'ji',
 '设': 'she',
 '评': 'ping',
 '试': 'shi',
 '误': 'wu',
 '说': 'shuo',
 '诺': 'nuo',
 '调': 'diao',
 '贝': 'bei',
 '负': 'fu',
 '质': 'zhi',
 '贴': 'tie',
 '资': 'zi',
 '距': 'ju',
 '路': 'lu',
 '踪': 'zong',
 '身': 'shen',
 '转': 'zhuan',
 '轴': 'zhou',
 '较': 'jiao',
 '辑': 'ji',
 '输': 'shu',
 '边': 'bian',
 '运': 'yun',
 '近': 'jin',
 '述': 'shu',
 '迷': 'mi',
 '追': 'zhui',
 '送': 'song',
 '逆': 'ni',
 '选': 'xuan',
 '透': 'tou',
 '通': 'tong',
 '速': 'su',
 '道': 'dao',
 '遮': 'zhe',
 '邻': 'lin',
 '配': 'pei',
 '采': 'cai',
 '重': 'zhong',
 '量': 'liang',
 '金': 'jin',
 '钳': 'qian',
 '铺': 'pu',
 '锐': 'rui',
 '错': 'cuo',
 '锥': 'zhui',
 '锯': 'ju',
 '镜': 'jing',
 '长': 'zhang',
 '门': 'men',
 '闭': 'bi',
 '间': 'jian',
 '阴': 'yin',
 '阵': 'zhen',
 '阻': 'zu',
 '附': 'fu',
 '降': 'jiang',
 '除': 'chu',
 '随': 'sui',
 '隔': 'ge',
 '集': 'ji',
 '非': 'fei',
 '面': 'mian',
 '顶': 'ding',
 '项': 'xiang',
 '预': 'yu',
 '颜': 'yan',
 '饱': 'bao',
 '马': 'ma',
 '骨': 'gu',
 '骼': 'ge',
 '高': 'gao',
 '勾': 'gou',
 '黑': 'hei',
 '鼠': 'shu',
 '齐': 'qi',
 '齿': 'chi',
 '龄': 'ling'}

PINYIN_GBK_RANGES = (
    (-20319, "a"), (-20317, "ai"), (-20304, "an"), (-20295, "ang"), (-20292, "ao"),
    (-20283, "ba"), (-20265, "bai"), (-20257, "ban"), (-20242, "bang"), (-20230, "bao"),
    (-20051, "bei"), (-20036, "ben"), (-20032, "beng"), (-20026, "bi"), (-20002, "bian"),
    (-19990, "biao"), (-19986, "bie"), (-19982, "bin"), (-19976, "bing"), (-19805, "bo"),
    (-19784, "bu"), (-19775, "ca"), (-19774, "cai"), (-19763, "can"), (-19756, "cang"),
    (-19751, "cao"), (-19746, "ce"), (-19741, "ceng"), (-19739, "cha"), (-19728, "chai"),
    (-19725, "chan"), (-19715, "chang"), (-19540, "chao"), (-19531, "che"), (-19525, "chen"),
    (-19515, "cheng"), (-19500, "chi"), (-19484, "chong"), (-19479, "chou"), (-19467, "chu"),
    (-19289, "chuai"), (-19288, "chuan"), (-19281, "chuang"), (-19275, "chui"), (-19270, "chun"),
    (-19263, "chuo"), (-19261, "ci"), (-19249, "cong"), (-19243, "cou"), (-19242, "cu"),
    (-19238, "cuan"), (-19235, "cui"), (-19227, "cun"), (-19224, "cuo"), (-19218, "da"),
    (-19212, "dai"), (-19038, "dan"), (-19023, "dang"), (-19018, "dao"), (-19006, "de"),
    (-19003, "deng"), (-18996, "di"), (-18977, "dian"), (-18961, "diao"), (-18952, "die"),
    (-18783, "ding"), (-18774, "diu"), (-18773, "dong"), (-18763, "dou"), (-18756, "du"),
    (-18741, "duan"), (-18735, "dui"), (-18731, "dun"), (-18722, "duo"), (-18710, "e"),
    (-18697, "en"), (-18696, "er"), (-18526, "fa"), (-18518, "fan"), (-18501, "fang"),
    (-18490, "fei"), (-18478, "fen"), (-18463, "feng"), (-18448, "fo"), (-18447, "fou"),
    (-18446, "fu"), (-18239, "ga"), (-18237, "gai"), (-18231, "gan"), (-18220, "gang"),
    (-18211, "gao"), (-18201, "ge"), (-18184, "gei"), (-18183, "gen"), (-18181, "geng"),
    (-18012, "gong"), (-17997, "gou"), (-17988, "gu"), (-17970, "gua"), (-17964, "guai"),
    (-17961, "guan"), (-17950, "guang"), (-17947, "gui"), (-17931, "gun"), (-17928, "guo"),
    (-17922, "ha"), (-17759, "hai"), (-17752, "han"), (-17733, "hang"), (-17730, "hao"),
    (-17721, "he"), (-17703, "hei"), (-17701, "hen"), (-17697, "heng"), (-17692, "hong"),
    (-17683, "hou"), (-17676, "hu"), (-17496, "hua"), (-17487, "huai"), (-17482, "huan"),
    (-17468, "huang"), (-17454, "hui"), (-17433, "hun"), (-17427, "huo"), (-17417, "ji"),
    (-17202, "jia"), (-17185, "jian"), (-16983, "jiang"), (-16970, "jiao"), (-16942, "jie"),
    (-16915, "jin"), (-16733, "jing"), (-16708, "jiong"), (-16706, "jiu"), (-16689, "ju"),
    (-16664, "juan"), (-16657, "jue"), (-16647, "jun"), (-16474, "ka"), (-16470, "kai"),
    (-16465, "kan"), (-16459, "kang"), (-16452, "kao"), (-16448, "ke"), (-16433, "ken"),
    (-16429, "keng"), (-16427, "kong"), (-16423, "kou"), (-16419, "ku"), (-16412, "kua"),
    (-16407, "kuai"), (-16403, "kuan"), (-16401, "kuang"), (-16393, "kui"), (-16220, "kun"),
    (-16216, "kuo"), (-16212, "la"), (-16205, "lai"), (-16202, "lan"), (-16187, "lang"),
    (-16180, "lao"), (-16171, "le"), (-16169, "lei"), (-16158, "leng"), (-16155, "li"),
    (-15959, "lia"), (-15958, "lian"), (-15944, "liang"), (-15933, "liao"), (-15920, "lie"),
    (-15915, "lin"), (-15903, "ling"), (-15889, "liu"), (-15878, "long"), (-15707, "lou"),
    (-15701, "lu"), (-15681, "lv"), (-15667, "luan"), (-15661, "lue"), (-15659, "lun"),
    (-15652, "luo"), (-15640, "ma"), (-15631, "mai"), (-15625, "man"), (-15454, "mang"),
    (-15448, "mao"), (-15436, "me"), (-15435, "mei"), (-15419, "men"), (-15416, "meng"),
    (-15408, "mi"), (-15394, "mian"), (-15385, "miao"), (-15377, "mie"), (-15375, "min"),
    (-15369, "ming"), (-15363, "miu"), (-15362, "mo"), (-15183, "mou"), (-15180, "mu"),
    (-15165, "na"), (-15158, "nai"), (-15153, "nan"), (-15150, "nang"), (-15149, "nao"),
    (-15144, "ne"), (-15143, "nei"), (-15141, "nen"), (-15140, "neng"), (-15139, "ni"),
    (-15128, "nian"), (-15121, "niang"), (-15119, "niao"), (-15117, "nie"), (-15110, "nin"),
    (-15109, "ning"), (-14941, "niu"), (-14937, "nong"), (-14933, "nu"), (-14930, "nv"),
    (-14929, "nuan"), (-14928, "nue"), (-14926, "nuo"), (-14922, "o"), (-14921, "ou"),
    (-14914, "pa"), (-14908, "pai"), (-14902, "pan"), (-14894, "pang"), (-14889, "pao"),
    (-14882, "pei"), (-14873, "pen"), (-14871, "peng"), (-14857, "pi"), (-14678, "pian"),
    (-14674, "piao"), (-14670, "pie"), (-14668, "pin"), (-14663, "ping"), (-14654, "po"),
    (-14645, "pu"), (-14630, "qi"), (-14594, "qia"), (-14429, "qian"), (-14407, "qiang"),
    (-14399, "qiao"), (-14384, "qie"), (-14379, "qin"), (-14368, "qing"), (-14355, "qiong"),
    (-14353, "qiu"), (-14345, "qu"), (-14170, "quan"), (-14159, "que"), (-14151, "qun"),
    (-14149, "ran"), (-14145, "rang"), (-14140, "rao"), (-14137, "re"), (-14135, "ren"),
    (-14125, "reng"), (-14123, "ri"), (-14122, "rong"), (-14112, "rou"), (-14109, "ru"),
    (-14099, "ruan"), (-14097, "rui"), (-14094, "run"), (-14092, "ruo"), (-14090, "sa"),
    (-14087, "sai"), (-14083, "san"), (-13917, "sang"), (-13914, "sao"), (-13910, "se"),
    (-13907, "sen"), (-13906, "seng"), (-13905, "sha"), (-13896, "shai"), (-13894, "shan"),
    (-13878, "shang"), (-13870, "shao"), (-13859, "she"), (-13847, "shen"), (-13831, "sheng"),
    (-13658, "shi"), (-13611, "shou"), (-13601, "shu"), (-13406, "shua"), (-13404, "shuai"),
    (-13400, "shuan"), (-13398, "shuang"), (-13395, "shui"), (-13391, "shun"), (-13387, "shuo"),
    (-13383, "si"), (-13367, "song"), (-13359, "sou"), (-13356, "su"), (-13343, "suan"),
    (-13340, "sui"), (-13329, "sun"), (-13326, "suo"), (-13318, "ta"), (-13147, "tai"),
    (-13138, "tan"), (-13120, "tang"), (-13107, "tao"), (-13096, "te"), (-13095, "teng"),
    (-13091, "ti"), (-13076, "tian"), (-13068, "tiao"), (-13063, "tie"), (-13060, "ting"),
    (-12888, "tong"), (-12875, "tou"), (-12871, "tu"), (-12860, "tuan"), (-12858, "tui"),
    (-12852, "tun"), (-12849, "tuo"), (-12838, "wa"), (-12831, "wai"), (-12829, "wan"),
    (-12812, "wang"), (-12802, "wei"), (-12607, "wen"), (-12597, "weng"), (-12594, "wo"),
    (-12585, "wu"), (-12556, "xi"), (-12359, "xia"), (-12346, "xian"), (-12320, "xiang"),
    (-12300, "xiao"), (-12120, "xie"), (-12099, "xin"), (-12089, "xing"), (-12074, "xiong"),
    (-12067, "xiu"), (-12058, "xu"), (-12039, "xuan"), (-11867, "xue"), (-11861, "xun"),
    (-11847, "ya"), (-11831, "yan"), (-11798, "yang"), (-11781, "yao"), (-11604, "ye"),
    (-11589, "yi"), (-11536, "yin"), (-11358, "ying"), (-11340, "yo"), (-11339, "yong"),
    (-11324, "you"), (-11303, "yu"), (-11097, "yuan"), (-11077, "yue"), (-11067, "yun"),
    (-11055, "za"), (-11052, "zai"), (-11045, "zan"), (-11041, "zang"), (-11038, "zao"),
    (-11024, "ze"), (-11020, "zei"), (-11019, "zen"), (-11018, "zeng"), (-11014, "zha"),
    (-10838, "zhai"), (-10832, "zhan"), (-10815, "zhang"), (-10800, "zhao"), (-10790, "zhe"),
    (-10780, "zhen"), (-10764, "zheng"), (-10587, "zhi"), (-10544, "zhong"), (-10533, "zhou"),
    (-10519, "zhu"), (-10331, "zhua"), (-10329, "zhuai"), (-10328, "zhuan"), (-10322, "zhuang"),
    (-10315, "zhui"), (-10309, "zhun"), (-10307, "zhuo"), (-10296, "zi"), (-10281, "zong"),
    (-10274, "zou"), (-10270, "zu"), (-10262, "zuan"), (-10260, "zui"), (-10256, "zun"),
    (-10254, "zuo"),
)


def _init_pinyin_transform() -> bool:
    global PINYIN_TRANSFORM_READY, PINYIN_CF, PINYIN_MANDARIN_LATIN, PINYIN_STRIP_MARKS
    if PINYIN_TRANSFORM_READY is not None:
        return PINYIN_TRANSFORM_READY
    PINYIN_TRANSFORM_READY = False
    if sys.platform != "darwin":
        return False
    path = ctypes.util.find_library("CoreFoundation")
    if not path:
        return False
    try:
        cf = ctypes.CDLL(path)
        cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
        cf.CFStringCreateWithCString.restype = ctypes.c_void_p
        cf.CFStringCreateMutableCopy.argtypes = [ctypes.c_void_p, ctypes.c_long, ctypes.c_void_p]
        cf.CFStringCreateMutableCopy.restype = ctypes.c_void_p
        cf.CFStringTransform.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_bool]
        cf.CFStringTransform.restype = ctypes.c_bool
        cf.CFStringGetCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
        cf.CFStringGetCString.restype = ctypes.c_bool
        cf.CFRelease.argtypes = [ctypes.c_void_p]
        cf.CFRelease.restype = None
        PINYIN_MANDARIN_LATIN = ctypes.c_void_p.in_dll(cf, "kCFStringTransformMandarinLatin")
        PINYIN_STRIP_MARKS = ctypes.c_void_p.in_dll(cf, "kCFStringTransformStripCombiningMarks")
    except Exception:
        return False
    PINYIN_CF = cf
    PINYIN_TRANSFORM_READY = True
    return True


def _system_pinyin(text: str) -> str:
    if not text or not _init_pinyin_transform():
        return ""
    source = mutable = None
    try:
        source = PINYIN_CF.CFStringCreateWithCString(None, text.encode("utf-8"), 0x08000100)
        if not source:
            return ""
        mutable = PINYIN_CF.CFStringCreateMutableCopy(None, 0, source)
        if not mutable:
            return ""
        if not PINYIN_CF.CFStringTransform(mutable, None, PINYIN_MANDARIN_LATIN, False):
            return ""
        PINYIN_CF.CFStringTransform(mutable, None, PINYIN_STRIP_MARKS, False)
        buffer = ctypes.create_string_buffer(max(1024, len(text.encode("utf-8")) * 12 + 64))
        if not PINYIN_CF.CFStringGetCString(mutable, buffer, len(buffer), 0x08000100):
            return ""
        return buffer.value.decode("utf-8", "ignore")
    except Exception:
        return ""
    finally:
        if mutable:
            PINYIN_CF.CFRelease(mutable)
        if source:
            PINYIN_CF.CFRelease(source)


def _gbk_pinyin(char: str) -> str:
    try:
        encoded = char.encode("gbk")
    except Exception:
        return ""
    if len(encoded) != 2:
        return ""
    value = encoded[0] * 256 + encoded[1] - 65536
    if value < PINYIN_GBK_RANGES[0][0]:
        return ""
    for index, (start, pinyin) in enumerate(PINYIN_GBK_RANGES):
        end = PINYIN_GBK_RANGES[index + 1][0] if index + 1 < len(PINYIN_GBK_RANGES) else 0
        if start <= value < end:
            return pinyin
    return ""


def _fallback_pinyin(text: str) -> str:
    parts = []
    phrases = sorted(PINYIN_PHRASE_TABLE.items(), key=lambda item: len(item[0]), reverse=True)
    index = 0
    while index < len(text):
        matched = False
        for phrase, pinyin in phrases:
            if text.startswith(phrase, index):
                parts.extend(pinyin.split())
                index += len(phrase)
                matched = True
                break
        if matched:
            continue
        ascii_word = re.match(r"[A-Za-z0-9]+", text[index:])
        if ascii_word:
            parts.append(ascii_word.group().lower())
            index += len(ascii_word.group())
            continue
        char = text[index]
        pinyin = PINYIN_CHAR_TABLE.get(char) or _gbk_pinyin(char)
        if pinyin:
            parts.append(pinyin)
        elif char.isascii() and char.isalnum():
            parts.append(char.lower())
        elif parts and parts[-1] != " ":
            parts.append(" ")
        index += 1
    return " ".join(part for part in parts if part and part != " ")


def _source_pinyin(text: str) -> str:
    if any(phrase in text for phrase in PINYIN_PHRASE_TABLE):
        return _fallback_pinyin(text)
    return _system_pinyin(text) or _fallback_pinyin(text)


def _pinyin_search_text(text: str) -> str:
    if not text or not re.search(r"[\u4e00-\u9fff]", text):
        return ""
    cached = PINYIN_TEXT_CACHE.get(text)
    if cached is not None:
        return cached
    raw = _normalize(_source_pinyin(text))
    if not raw:
        PINYIN_TEXT_CACHE[text] = ""
        return ""
    syllables = raw.split()
    compact = "".join(syllables)
    initials = "".join(part[0] for part in syllables if part)
    variants = []
    if "栅格" in text:
        alternate = _normalize(_source_pinyin(text.replace("栅格", "山格")))
        if alternate and alternate != raw:
            alternate_syllables = alternate.split()
            variants.extend([
                alternate,
                "".join(alternate_syllables),
                "".join(part[0] for part in alternate_syllables if part),
            ])
    value = _normalize(" ".join([raw, compact, initials, *variants]))
    PINYIN_TEXT_CACHE[text] = value
    return value


def _pinyin_profile(text: str) -> tuple[str, tuple[int, ...], str, str]:
    if not text or not re.search(r"[\u4e00-\u9fff]", text):
        return "", (), "", ""
    cached = PINYIN_PROFILE_CACHE.get(text)
    if cached is not None:
        return cached
    raw = _normalize(_source_pinyin(text))
    if not raw:
        value = ("", (), "", "")
        PINYIN_PROFILE_CACHE[text] = value
        return value
    syllables = raw.split()
    compact = "".join(syllables)
    boundaries = []
    position = 0
    for syllable in syllables:
        position += len(syllable)
        boundaries.append(position)
    initials = "".join(part[0] for part in syllables if part)
    search_text = _normalize(" ".join([raw, compact, initials]))
    value = (compact, tuple(boundaries), initials, search_text)
    PINYIN_PROFILE_CACHE[text] = value
    return value


def _alternate_pinyin_profiles(text: str) -> list[tuple[str, tuple[int, ...], str, str]]:
    profiles = []
    if "栅格" in text:
        alternate = text.replace("栅格", "山格")
        if alternate != text:
            profiles.append(_pinyin_profile(alternate))
    return [profile for profile in profiles if profile[0]]


def _preferences():
    addon = bpy.context.preferences.addons.get(ADDON_ID)
    return addon.preferences if addon else None


def _settings_path() -> Path:
    try:
        config_dir = bpy.utils.user_resource("CONFIG", path="", create=True)
    except Exception:
        config_dir = str(Path.home())
    return Path(config_dir) / SETTINGS_FILENAME


def _snippets_path() -> Path:
    prefs = _preferences()
    custom_path = getattr(prefs, "snippet_library_path", "") if prefs else ""
    if isinstance(custom_path, str) and custom_path.strip():
        return Path(bpy.path.abspath(custom_path.strip()))
    try:
        config_dir = bpy.utils.user_resource("CONFIG", path="", create=True)
    except Exception:
        config_dir = str(Path.home())
    return Path(config_dir) / SNIPPETS_FILENAME


def _load_settings() -> dict:
    return SETTINGS_STORE.read(_settings_path())


def _settings_value(name, default=None):
    # Read small settings without copying the much larger node-index cache.
    return SETTINGS_STORE.read(_settings_path(), name, default)


def _write_settings(data: dict):
    try:
        SETTINGS_STORE.write(_settings_path(), data)
    except (OSError, ValueError, TypeError) as exc:
        print(f"Node Console: could not save settings: {exc}")
        return False
    return True


def _update_settings(changes: dict) -> bool:
    # Merge only changed fields, without deep-copying all editor indexes.
    try:
        SETTINGS_STORE.update(_settings_path(), changes)
    except (OSError, ValueError, TypeError) as exc:
        print(f"Node Console: could not save settings: {exc}")
        return False
    return True


def _load_snippet_store() -> dict:
    data = SNIPPETS_STORE.read(_snippets_path())
    snippets = data.get("snippets", [])
    if not isinstance(snippets, list):
        snippets = []
    try:
        version = int(data.get("version", SNIPPET_SCHEMA_VERSION) or SNIPPET_SCHEMA_VERSION)
    except (TypeError, ValueError, OverflowError):
        version = SNIPPET_SCHEMA_VERSION
    return {"version": version, "snippets": [item for item in snippets if isinstance(item, dict)]}


def _save_snippet_store(data: dict):
    payload = {
        "version": SNIPPET_SCHEMA_VERSION,
        "snippets": data.get("snippets", []) if isinstance(data.get("snippets", []), list) else [],
    }
    SNIPPETS_STORE.write(_snippets_path(), payload)
    SNIPPET_SEARCH_CACHE.clear()


def _load_snippets() -> list[dict]:
    return _load_snippet_store().get("snippets", [])


def _save_snippets(snippets: list[dict]):
    _save_snippet_store({"snippets": snippets})


def _save_preference_settings():
    if PREFERENCES_LOADING:
        return
    prefs = _preferences()
    if not prefs:
        return

    _update_settings(
        {
            "display_mode": prefs.display_mode,
            "search_language": prefs.search_language,
            "chinese_fuzzy_match": prefs.chinese_fuzzy_match,
            "ui_scale": prefs.ui_scale,
            "shortcut_key": prefs.shortcut_key,
            "shortcut_shift": prefs.shortcut_shift,
            "shortcut_ctrl": prefs.shortcut_ctrl,
            "shortcut_alt": prefs.shortcut_alt,
            "shortcut_oskey": prefs.shortcut_oskey,
            "snippet_shortcut_key": prefs.snippet_shortcut_key,
            "snippet_shortcut_shift": prefs.snippet_shortcut_shift,
            "snippet_shortcut_ctrl": prefs.snippet_shortcut_ctrl,
            "snippet_shortcut_alt": prefs.snippet_shortcut_alt,
            "snippet_shortcut_oskey": prefs.snippet_shortcut_oskey,
            "scan_asset_libraries": prefs.scan_asset_libraries,
            "category_color_mode": prefs.category_color_mode,
            "console_width": prefs.console_width,
            "snippet_library_path": prefs.snippet_library_path,
            "snippet_nodes_expanded": prefs.snippet_nodes_expanded,
            "accept_beta_updates": getattr(prefs, "accept_beta_updates", False),
            "ai_enabled": getattr(prefs, "ai_enabled", False),
            "settings_version": 2,
        }
    )


def _load_preferences_from_settings():
    global PREFERENCES_LOADING
    prefs = _preferences()
    if not prefs:
        return

    data = SETTINGS_STORE.read(_settings_path(), project=lambda raw: {
        key: value for key, value in raw.items() if key not in {"asset_index", "search_index_cache"}
    })
    if data.get("settings_version", 1) < 2 and isinstance(data.get("ui_scale"), (int, float)):
        data["ui_scale"] = max(0.5, min(2.0, float(data["ui_scale"]) / 1.7))
        data["settings_version"] = 2
        _update_settings({"ui_scale": data["ui_scale"], "settings_version": 2})
    if "category_color_mode" not in data and "show_category_color_tags" in data:
        data["category_color_mode"] = "BLOCK" if data.get("show_category_color_tags") else "OFF"
    PREFERENCES_LOADING = True
    try:
        # Keep custom URLs from earlier AI previews on their original provider.
        if (not prefs.is_property_set("ai_provider") and prefs.ai_endpoint.strip()
                and prefs.ai_endpoint.strip() != ai_client.DEFAULT_URL):
            prefs.ai_provider = "CUSTOM"
            prefs.ai_custom_models = prefs.ai_models
            prefs.ai_models = ai_client.DEFAULT_MODEL
        # Neither an expanded settings panel nor accepting prereleases is AI consent.
        if isinstance(data.get("ai_enabled"), bool):
            prefs.ai_enabled = data["ai_enabled"]
        # Old display preferences imply the original Chinese secondary language.
        # Only a fresh installation follows Blender's current interface locale.
        if "search_language" not in data and not prefs.is_property_set("search_language"):
            legacy_display = "display_mode" in data or prefs.is_property_set("display_mode")
            prefs.search_language = "zh_HANS" if legacy_display else _default_search_language()
        for name in ("search_language", "display_mode", "chinese_fuzzy_match", "ui_scale", "shortcut_key", "shortcut_shift", "shortcut_ctrl", "shortcut_alt", "shortcut_oskey", "snippet_shortcut_key", "snippet_shortcut_shift", "snippet_shortcut_ctrl", "snippet_shortcut_alt", "snippet_shortcut_oskey", "scan_asset_libraries", "category_color_mode", "console_width", "snippet_library_path", "snippet_nodes_expanded", "accept_beta_updates"):
            if name in data:
                try:
                    setattr(prefs, name, data[name])
                except Exception:
                    pass
        if prefs.search_language == "en_US":
            prefs.display_mode = "ENGLISH"
        elif "display_mode" not in data and not prefs.is_property_set("display_mode"):
            prefs.display_mode = "ENGLISH_CHINESE"
    finally:
        PREFERENCES_LOADING = False


def _resolution_scale() -> float:
    preferences = getattr(bpy.context, "preferences", None)
    view = getattr(preferences, "view", None) if preferences else None
    value = getattr(view, "ui_scale", None)
    if isinstance(value, (int, float)) and value > 0:
        return float(value)
    return 1.0


def _ui_scale() -> float:
    prefs = _preferences()
    addon_scale = max(0.5, min(2.0, prefs.ui_scale)) if prefs else 1.0
    return addon_scale * 1.7 * _resolution_scale()


def _console_width() -> float:
    prefs = _preferences()
    value = getattr(prefs, "console_width", PANEL_WIDTH) if prefs else PANEL_WIDTH
    if not isinstance(value, (int, float)):
        return float(PANEL_WIDTH)
    return max(PANEL_MIN_WIDTH, min(PANEL_MAX_WIDTH, float(value)))


def _scaled(value: float, scale: float) -> float:
    return round(value * scale)


def _load_string_list(name: str) -> list[str]:
    raw = _settings_value(name, [])
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, str)]


def _save_string_list(name: str, values: list[str]):
    _update_settings({name: values})


def _load_favorites() -> set[str]:
    return set(_load_string_list("favorites"))


def _load_shortcuts() -> list[str]:
    seen = set()
    shortcuts = []
    for identifier in _load_string_list("shortcuts"):
        if identifier not in seen:
            shortcuts.append(identifier)
            seen.add(identifier)
    return shortcuts


def _load_favorite_meta() -> dict[str, str]:
    raw = _settings_value("favorite_meta", {})
    if not isinstance(raw, dict):
        return {}
    return {key: value for key, value in raw.items() if isinstance(key, str) and isinstance(value, str)}


def _valid_node_tree_ids() -> set[str]:
    return {tree_id for tree_id, _label in NODE_TREE_GROUPS if tree_id}


def _available_trees_for_identifier(identifier: str, fallback_tree_id: str = "") -> set[str]:
    trees = set()
    if fallback_tree_id in _valid_node_tree_ids():
        trees.add(fallback_tree_id)
    inferred = _infer_identifier_tree(identifier)
    if inferred in _valid_node_tree_ids():
        trees.add(inferred)
    return trees


def _load_identifier_tree_meta(name: str) -> dict[str, set[str]]:
    raw = _settings_value(name, {})
    if not isinstance(raw, dict):
        return {}
    valid_trees = _valid_node_tree_ids()
    result: dict[str, set[str]] = {}
    for key, value in raw.items():
        if not isinstance(key, str):
            continue
        if isinstance(value, str):
            trees = {value} if value in valid_trees else set()
        elif isinstance(value, list):
            trees = {item for item in value if isinstance(item, str) and item in valid_trees}
        else:
            trees = set()
        if trees:
            result[key] = trees
    return result


def _infer_identifier_tree(identifier: str) -> str:
    entry = NODE_ENTRY_BY_ID.get(identifier)
    node_type = entry.node_type if entry else identifier
    if "CompositorNode" in node_type:
        return "CompositorNodeTree"
    if "GeometryNode" in node_type or "FunctionNode" in node_type or node_type in {"NodeClosureInput", "NodeClosureOutput"}:
        return "GeometryNodeTree"
    if "ShaderNode" in node_type:
        return "ShaderNodeTree"
    return ""


def _identifier_trees(identifier: str, tree_meta: dict[str, set[str]]) -> set[str]:
    trees = tree_meta.get(identifier)
    if trees:
        return set(trees)
    snippet_tree = _snippet_tree_for_identifier(identifier)
    if snippet_tree:
        return {snippet_tree}
    inferred = _infer_identifier_tree(identifier)
    return {inferred} if inferred else {""}


def _group_identifiers_by_tree(identifiers, tree_meta: dict[str, set[str]]) -> dict[str, list[str]]:
    groups = {tree_id: [] for tree_id, _label in NODE_TREE_GROUPS}
    for identifier in identifiers:
        for tree_id in sorted(_identifier_trees(identifier, tree_meta)):
            groups.setdefault(tree_id, []).append(identifier)
    return groups


def _load_favorites_for_tree(tree_id: str) -> set[str]:
    favorites = _load_favorites()
    tree_meta = _load_identifier_tree_meta("favorite_tree_meta")
    if tree_id not in _valid_node_tree_ids():
        return favorites
    return {
        identifier
        for identifier in favorites
        if tree_id in _identifier_trees(identifier, tree_meta)
    }


def _load_shortcuts_for_tree(tree_id: str) -> list[str]:
    shortcuts = _load_shortcuts()
    tree_meta = _load_identifier_tree_meta("shortcut_tree_meta")
    if tree_id not in _valid_node_tree_ids():
        return shortcuts
    available = [
        identifier
        for identifier in shortcuts
        if tree_id in _identifier_trees(identifier, tree_meta)
    ]
    orders = _settings_value("shortcut_order_by_tree", {})
    order = orders.get(tree_id, []) if isinstance(orders, dict) else []
    if not isinstance(order, list):
        return available
    ordered = list(dict.fromkeys(item for item in order if isinstance(item, str) and item in available))
    return ordered + [item for item in available if item not in ordered]


def _decode_asset_index(raw) -> list[dict]:
    if not isinstance(raw, list):
        return []

    entries = []
    seen = set()
    for item in raw:
        if isinstance(item, dict):
            blend_path = item.get("path")
            name = item.get("name")
            category = item.get("category", "Asset")
            color_tag = item.get("color_tag", "")
            description = item.get("description", "")
            tree_type = item.get("tree_type", "")
        elif isinstance(item, (list, tuple)) and len(item) >= 2:
            blend_path, name = item[:2]
            category = "Asset"
            color_tag = ""
            description = ""
            tree_type = ""
        else:
            continue
        if not isinstance(blend_path, str) or not isinstance(name, str):
            continue
        key = (blend_path, name)
        if key in seen:
            continue
        seen.add(key)
        entries.append({
            "path": blend_path,
            "name": name,
            "category": category if isinstance(category, str) and category else "Asset",
            "color_tag": color_tag if isinstance(color_tag, str) else "",
            "description": description if isinstance(description, str) else "",
            "tree_type": tree_type if isinstance(tree_type, str) else "",
            "menu_catalog": str(item.get("menu_catalog", "") or "") if isinstance(item, dict) else "",
            "catalog_path": str(item.get("catalog_path", "") or "") if isinstance(item, dict) else "",
        })
    return entries


@lru_cache(maxsize=1)
def _asset_snapshot(revision):
    # Internal, read-only projection. The revision also changes on external
    # edits, path changes, and failed reads; never expose the cached dicts.
    return SETTINGS_STORE.derive(_settings_path(), "asset_index", _decode_asset_index)


def _load_asset_index() -> list[dict]:
    return [item.copy() for item in _asset_snapshot(SETTINGS_STORE.refresh(_settings_path()))]


def _save_asset_index(entries: list[dict]):
    _update_settings({"asset_index": entries})


def _node_tree_id(context) -> str:
    tree = getattr(getattr(context, "space_data", None), "edit_tree", None)
    return getattr(tree, "bl_idname", "") or "NodeTree"


def _snippet_category_label(category: str) -> str:
    category = "NONE" if str(category or "").upper() == "CUSTOM" else str(category or "NONE")
    label = next((item[1] for item in SNIPPET_CATEGORY_ITEMS if item[0] == category), category.title())
    return _ui_text(label)


def _snippet_category_color_type(category: str) -> str:
    category = "NONE" if str(category or "").upper() == "CUSTOM" else str(category or "NONE")
    mapping = {
        "INPUT": "input",
        "OUTPUT": "output",
        "GEOMETRY": "geometry",
        "SHADER": "shader",
        "COLOR": "color",
        "CONVERTER": "converter",
        "VECTOR": "vector",
        "TEXTURE": "texture",
        "FILTER": "compositor_filter",
        "MASK": "compositor_mask",
        "DISTORT": "compositor_distort",
        "UTILITY": "converter",
        "LAYOUT": "output",
        "NONE": "none",
    }
    return mapping.get(category, "none")


def _snippet_category_for_node(node, tree_id: str = "") -> str:
    bl_idname = getattr(node, "bl_idname", "")
    node_type = getattr(node, "type", "")
    name_text = _normalize(" ".join([bl_idname, node_type, getattr(node, "label", ""), getattr(node, "name", "")]))
    if bl_idname in {"NodeGroupInput"}:
        return "INPUT"
    if bl_idname in {"NodeGroupOutput"}:
        return "OUTPUT"
    if "output" in name_text:
        return "OUTPUT"
    if "input" in name_text:
        return "INPUT"
    if tree_id == "ShaderNodeTree":
        if "tex" in bl_idname.lower() or "texture" in name_text:
            return "TEXTURE"
        if "vector" in name_text or "normal" in name_text or "mapping" in name_text:
            return "VECTOR"
        if "mix" in name_text or "color" in name_text or "rgb" in name_text:
            return "COLOR"
        if "math" in name_text or "converter" in name_text or "blackbody" in name_text or "wavelength" in name_text:
            return "CONVERTER"
        if bl_idname.startswith("ShaderNode"):
            return "SHADER"
    if tree_id == "CompositorNodeTree":
        if any(word in name_text for word in ("filter", "blur", "glare", "sharpen", "tone")):
            return "FILTER"
        if any(word in name_text for word in ("mask", "matte", "key")):
            return "MASK"
        if any(word in name_text for word in ("distort", "lens", "aberration", "flip", "rotate", "scale", "transform")):
            return "DISTORT"
        if any(word in name_text for word in ("color", "rgb", "hue", "saturation")):
            return "COLOR"
        if any(word in name_text for word in ("convert", "math", "normalize", "blackbody", "alpha")):
            return "CONVERTER"
    if bl_idname.startswith("FunctionNode") or "math" in name_text or "converter" in name_text:
        return "CONVERTER"
    if "vector" in name_text or "rotation" in name_text:
        return "VECTOR"
    if "texture" in name_text:
        return "TEXTURE"
    if bl_idname.startswith("GeometryNode"):
        return "GEOMETRY"
    return "NONE"


def _snippet_tree_for_identifier(identifier: str) -> str:
    if not isinstance(identifier, str) or not identifier.startswith("snippet:"):
        return ""
    snippet_id = identifier.split(":", 1)[1]
    for snippet in _snippet_search_snapshot()["snippets"]:
        if snippet.get("id") == snippet_id:
            return str(snippet.get("tree_type", ""))
    return ""


def _snippet_node_color() -> tuple[float, float, float, float]:
    return (0.46, 0.46, 0.48, 1.0)


def _current_edit_tree(context):
    space = getattr(context, "space_data", None)
    return getattr(space, "edit_tree", None) or getattr(space, "node_tree", None)


def _snippet_category_items_for_tree(tree_id: str):
    return SNIPPET_CATEGORY_ENUM_BY_TREE.get(tree_id, SNIPPET_CATEGORY_NONE)


def _coerce_snippet_category_for_tree(category: str, tree_id: str) -> str:
    category = "NONE" if str(category or "").upper() == "CUSTOM" else str(category or "NONE")
    valid = {item[0] for item in _snippet_category_items_for_tree(tree_id)}
    return category if category in valid else "NONE"


def _snippet_category_enum_items(self, context):
    tree_id = getattr(self, "category_tree_id", "")
    if not tree_id:
        tree_id = getattr(_current_edit_tree(context), "bl_idname", "")
    return _snippet_category_items_for_tree(tree_id)


def _jsonable_value(value):
    if isinstance(value, (str, bool, int, float)) or value is None:
        return value
    if isinstance(value, (list, tuple)):
        return [_jsonable_value(item) for item in value]
    try:
        return list(value)
    except Exception:
        return str(value)


def _set_socket_default(socket, value):
    if not hasattr(socket, "default_value"):
        return
    try:
        current = socket.default_value
        if isinstance(current, (int, float, bool, str)):
            socket.default_value = value
        else:
            socket.default_value = value
    except Exception:
        pass


def _node_parent_chain_contains(node, frame) -> bool:
    parent = getattr(node, "parent", None)
    while parent:
        if parent == frame:
            return True
        parent = getattr(parent, "parent", None)
    return False


def _nodes_inside_frame(tree, frame) -> set:
    return {node for node in tree.nodes if node == frame or _node_parent_chain_contains(node, frame)}


def _selected_snippet_seed_nodes(tree) -> tuple[set, list]:
    selected = [node for node in tree.nodes if getattr(node, "select", False)]
    selected_frames = [node for node in selected if getattr(node, "type", "") == "FRAME" or getattr(node, "bl_idname", "") == "NodeFrame"]
    if not selected:
        return set(), []

    included = set()
    top_units = []
    for frame in selected_frames:
        included.update(_nodes_inside_frame(tree, frame))
        top_units.append(frame)
    for node in selected:
        if node in included:
            continue
        included.add(node)
        top_units.append(node)
    return included, top_units


def _top_units_need_outer_frame(top_units: list) -> bool:
    if len(top_units) != 1:
        return True
    unit = top_units[0]
    return not (getattr(unit, "type", "") == "FRAME" or getattr(unit, "bl_idname", "") == "NodeFrame")


def _ensure_snippet_frame(tree, title: str) -> tuple[set, object | None]:
    included, top_units = _selected_snippet_seed_nodes(tree)
    if not included:
        return set(), None

    if not _top_units_need_outer_frame(top_units):
        frame = top_units[0]
        if title:
            frame.label = title
        included.update(_nodes_inside_frame(tree, frame))
        return included, frame

    frame = tree.nodes.new(type="NodeFrame")
    frame.label = title
    frame.name = title or frame.name
    if top_units:
        min_x = min(float(node.location.x) for node in top_units)
        max_y = max(float(node.location.y) for node in top_units)
        frame.location = (min_x - 40, max_y + 60)
    for node in top_units:
        if node != frame:
            node.parent = frame
    included.add(frame)
    return included, frame


def _snippet_default_category(tree, nodes: set, tree_id: str) -> str:
    if not nodes:
        return "NONE"
    internal_links = [link for link in tree.links if link.from_node in nodes and link.to_node in nodes]
    if not internal_links:
        return "NONE"
    from_nodes = {link.from_node for link in internal_links}
    terminal_links = [link for link in internal_links if link.to_node not in from_nodes] or internal_links
    terminal_links.sort(key=lambda link: (float(link.to_node.location.x), -float(link.to_node.location.y)))
    return _snippet_category_for_node(terminal_links[-1].to_node, tree_id)


def _collect_node_properties(node) -> dict:
    skip = {
        "name", "label", "location", "select", "parent", "width", "height", "dimensions",
        "hide", "mute", "show_options", "show_preview", "color", "use_custom_color",
        "rna_type", "type", "bl_idname", "inputs", "outputs", "internal_links",
    }
    props = {}
    for prop in getattr(node.bl_rna, "properties", []):
        identifier = getattr(prop, "identifier", "")
        if not identifier or identifier in skip or getattr(prop, "is_readonly", False):
            continue
        try:
            value = getattr(node, identifier)
        except Exception:
            continue
        if hasattr(value, "bl_rna"):
            continue
        if isinstance(value, (str, bool, int, float)) or value is None or isinstance(value, (tuple, list)):
            props[identifier] = _jsonable_value(value)
    return props


def _apply_node_properties(node, props: dict):
    for name, value in (props or {}).items():
        try:
            setattr(node, name, value)
        except Exception:
            pass


def _socket_defaults(sockets) -> list:
    values = []
    for index, socket in enumerate(sockets):
        if not hasattr(socket, "default_value"):
            continue
        try:
            values.append({"index": index, "identifier": getattr(socket, "identifier", ""), "name": getattr(socket, "name", ""), "value": _jsonable_value(socket.default_value)})
        except Exception:
            pass
    return values


def _apply_socket_defaults(sockets, values: list):
    for item in values or []:
        socket = None
        identifier = item.get("identifier", "")
        if identifier:
            socket = next((candidate for candidate in sockets if getattr(candidate, "identifier", "") == identifier), None)
        if socket is None:
            index = item.get("index")
            if isinstance(index, int) and 0 <= index < len(sockets):
                socket = sockets[index]
        if socket is not None:
            _set_socket_default(socket, item.get("value"))


def _socket_index(sockets, socket) -> int:
    for index, candidate in enumerate(sockets):
        if candidate == socket:
            return index
    return -1


def _socket_lookup(sockets, item: dict):
    identifier = item.get("identifier", "")
    if identifier:
        found = next((socket for socket in sockets if getattr(socket, "identifier", "") == identifier), None)
        if found:
            return found
    index = item.get("index")
    if isinstance(index, int) and 0 <= index < len(sockets):
        return sockets[index]
    name = item.get("name", "")
    if name:
        return next((socket for socket in sockets if getattr(socket, "name", "") == name), None)
    return None


def _serialize_snippet_nodes(tree, nodes: set, root_frame) -> dict:
    ordered = sorted(nodes, key=lambda node: (0 if node == root_frame else 1, float(node.location.x), -float(node.location.y), getattr(node, "name", "")))
    index_by_node = {node: index for index, node in enumerate(ordered)}
    origin_x = float(getattr(root_frame, "location", (0, 0))[0]) if root_frame else min(float(node.location.x) for node in ordered)
    origin_y = float(getattr(root_frame, "location", (0, 0))[1]) if root_frame else max(float(node.location.y) for node in ordered)
    node_items = []
    for node in ordered:
        parent = getattr(node, "parent", None)
        parent_index = index_by_node.get(parent, -1)
        node_tree = getattr(node, "node_tree", None)
        if parent_index >= 0:
            node_location = [float(node.location.x), float(node.location.y)]
        else:
            node_location = [float(node.location.x) - origin_x, float(node.location.y) - origin_y]
        node_items.append({
            "bl_idname": getattr(node, "bl_idname", ""),
            "type": getattr(node, "type", ""),
            "label": getattr(node, "label", ""),
            "name": getattr(node, "name", ""),
            "parent": parent_index,
            "location": node_location,
            "width": float(getattr(node, "width", 0.0) or 0.0),
            "height": float(getattr(node, "height", 0.0) or 0.0),
            "props": _collect_node_properties(node),
            "input_defaults": _socket_defaults(getattr(node, "inputs", [])),
            "output_defaults": _socket_defaults(getattr(node, "outputs", [])),
            "node_tree": getattr(node_tree, "name", "") if node_tree else "",
        })
    link_items = []
    for link in tree.links:
        if link.from_node not in index_by_node or link.to_node not in index_by_node:
            continue
        link_items.append({
            "from_node": index_by_node[link.from_node],
            "from_socket": {
                "index": _socket_index(link.from_node.outputs, link.from_socket),
                "identifier": getattr(link.from_socket, "identifier", ""),
                "name": getattr(link.from_socket, "name", ""),
            },
            "to_node": index_by_node[link.to_node],
            "to_socket": {
                "index": _socket_index(link.to_node.inputs, link.to_socket),
                "identifier": getattr(link.to_socket, "identifier", ""),
                "name": getattr(link.to_socket, "name", ""),
            },
        })
    return {"nodes": node_items, "links": link_items}


def _canonical_snippet_payload(payload: dict) -> dict:
    nodes = []
    for item in payload.get("nodes", []):
        nodes.append({
            "bl_idname": item.get("bl_idname", ""),
            "type": item.get("type", ""),
            "parent": item.get("parent", -1),
            "props": item.get("props", {}),
            "input_defaults": item.get("input_defaults", []),
            "output_defaults": item.get("output_defaults", []),
            "node_tree": item.get("node_tree", ""),
        })
    return {"nodes": nodes, "links": payload.get("links", [])}


def _snippet_content_hash(payload: dict) -> str:
    canonical = _canonical_snippet_payload(payload)
    text = json.dumps(canonical, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _snippet_identifier() -> str:
    return f"snippet_{int(time.time() * 1000)}_{hashlib.sha1(str(time.monotonic()).encode()).hexdigest()[:8]}"


def _snippet_to_entry(snippet: dict) -> NodeSearchEntry:
    name = str(snippet.get("name", "") or "Snippet Node")
    category = str(snippet.get("category", "NONE") or "NONE")
    if category == "CUSTOM":
        category = "NONE"
    category_label = _snippet_category_label(category)
    english_category = f"Snippet Node > {next((item[1] for item in SNIPPET_CATEGORY_ITEMS if item[0] == category), category.title())}"
    chinese_category = f"{_ui_text('Snippet Node')} > {category_label}"
    identifier = f"snippet:{snippet.get('id', '')}"
    search_text = " ".join([
        name,
        category_label,
        english_category,
        _pinyin_search_text(name) if _search_language() == "zh_HANS" else "",
        _pinyin_search_text(category_label) if _search_language() == "zh_HANS" else "",
    ])
    return NodeSearchEntry(
        identifier=identifier,
        category=english_category,
        english=f"{english_category} > {name}",
        chinese=f"{chinese_category} > {name}",
        label=name,
        description=str(snippet.get("description", "")),
        kind="SNIPPET",
        node_type=f"Snippet:{_snippet_category_color_type(category)}",
        search_text=_normalize(node_registry.search_key(search_text, _search_language())),
    )


def _snippet_summaries(items):
    summaries = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        summary = {key: item[key] for key in ("id", "name", "category", "tree_type", "description") if key in item}
        payload = item.get("payload", {})
        for source, target in (("nodes", "node_count"), ("links", "link_count")):
            values = payload.get(source) if isinstance(payload, dict) else None
            summary[target] = len(values) if isinstance(values, list) else 0
        summaries.append(summary)
    return summaries


def _snippet_search_snapshot():
    revision = SNIPPETS_STORE.refresh(_snippets_path())
    key = (revision, _is_chinese_interface(), _display_mode(), _search_language())
    if SNIPPET_SEARCH_CACHE.get("key") != key:
        snippets = SNIPPETS_STORE.read(_snippets_path(), "snippets", [], project=_snippet_summaries)
        SNIPPET_SEARCH_CACHE.clear()
        SNIPPET_SEARCH_CACHE.update(key=key, snippets=snippets, trees={})
    return SNIPPET_SEARCH_CACHE


def _search_snippets(query: str, tree_id: str, favorites: set[str]) -> list[NodeSearchEntry]:
    global SNIPPET_ENTRY_BY_ID
    snapshot = _snippet_search_snapshot()
    if tree_id not in snapshot["trees"]:
        snippets = [item for item in snapshot["snippets"] if item.get("tree_type") == tree_id]
        entries = [_snippet_to_entry(snippet) for snippet in snippets]
        snapshot["trees"][tree_id] = (entries, {entry.identifier: snippet
                                                for entry, snippet in zip(entries, snippets)})
    cached_entries, SNIPPET_ENTRY_BY_ID = snapshot["trees"][tree_id]
    # Favorites are live; sort a separate list, never mutate the cached source order.
    entries = sorted(cached_entries, key=lambda entry: (entry.identifier not in favorites, entry.label.lower()))
    if not _normalize(query):
        return entries
    return _search_entries_from_list(entries, query, favorites)


def _search_entries_from_list(entries: list[NodeSearchEntry], query: str, favorites: set[str] | None = None) -> list[NodeSearchEntry]:
    favorites = favorites or set()
    scored = []
    normalized_query = _normalize(node_registry.search_key(query, _search_language()))
    compact_query = normalized_query.replace(" ", "")
    for index, entry in enumerate(entries):
        text = entry.search_text or _normalize(" ".join([entry.english, entry.chinese, entry.label]))
        compact_text = text.replace(" ", "")
        score = None
        if normalized_query in text:
            score = 120
        elif compact_query and compact_query in compact_text:
            score = 100
        elif _ordered_chars_match(compact_query, compact_text):
            score = 60
        if entry.language != "zh_HANS":
            level = search_language.extension_level(entry._language_profile, normalized_query, entry.language)
            if level:
                score = max(score or 0, 100 + level)
        if score is None:
            continue
        label = _normalize(node_registry.search_key(entry.label, entry.language))
        if label.startswith(normalized_query):
            score += 400
        elif normalized_query in label:
            score += 180
        if entry.identifier in favorites:
            score += 260
        scored.append((entry.identifier not in favorites, -score, index, entry))
    scored.sort(key=lambda item: (item[0], item[1]))
    return [item[-1] for item in scored]


def _insert_snippet(context, entry: NodeSearchEntry):
    tree_id = _node_tree_id(context)

    def selected_snippet(items):
        return next((item for item in items if isinstance(item, dict)
                     and f"snippet:{item.get('id', '')}" == entry.identifier
                     and item.get("tree_type") == tree_id), None) if isinstance(items, list) else None

    snippet = SNIPPETS_STORE.read(_snippets_path(), "snippets", [], project=selected_snippet)
    if not snippet:
        return None
    tree = _current_edit_tree(context)
    space = getattr(context, "space_data", None)
    if not tree or not space:
        return None
    payload = snippet.get("payload", {})
    node_items = payload.get("nodes", [])
    link_items = payload.get("links", [])
    if not node_items:
        return None

    for node in tree.nodes:
        node.select = False

    created = []
    cursor = getattr(space, "cursor_location", None)
    cursor_x = float(cursor.x) if cursor else 0.0
    cursor_y = float(cursor.y) if cursor else 0.0
    for item in node_items:
        bl_idname = item.get("bl_idname", "")
        try:
            node = tree.nodes.new(type=bl_idname)
        except Exception:
            created.append(None)
            continue
        node.label = item.get("label", "")
        _apply_node_properties(node, item.get("props", {}))
        node_tree_name = item.get("node_tree", "")
        if node_tree_name and hasattr(node, "node_tree"):
            node_group = bpy.data.node_groups.get(node_tree_name)
            if node_group:
                try:
                    node.node_tree = node_group
                except Exception:
                    pass
        if item.get("width"):
            try:
                node.width = float(item.get("width"))
            except Exception:
                pass
        _apply_socket_defaults(getattr(node, "inputs", []), item.get("input_defaults", []))
        _apply_socket_defaults(getattr(node, "outputs", []), item.get("output_defaults", []))
        node.select = True
        created.append(node)

    for index, item in enumerate(node_items):
        if index >= len(created) or created[index] is None:
            continue
        parent_index = item.get("parent", -1)
        if isinstance(parent_index, int) and 0 <= parent_index < len(created) and parent_index != index and created[parent_index] is not None:
            try:
                created[index].parent = created[parent_index]
            except Exception:
                pass

    for index, item in enumerate(node_items):
        if index >= len(created) or created[index] is None:
            continue
        location = item.get("location", [0.0, 0.0])
        if not (isinstance(location, list) and len(location) >= 2):
            continue
        parent_index = item.get("parent", -1)
        try:
            if isinstance(parent_index, int) and parent_index >= 0:
                created[index].location = (float(location[0]), float(location[1]))
            else:
                created[index].location = (cursor_x + float(location[0]), cursor_y + float(location[1]))
        except Exception:
            pass

    for item in link_items:
        from_index = item.get("from_node", -1)
        to_index = item.get("to_node", -1)
        if not isinstance(from_index, int) or not isinstance(to_index, int):
            continue
        if not (0 <= from_index < len(created) and 0 <= to_index < len(created)):
            continue
        if created[from_index] is None or created[to_index] is None:
            continue
        from_socket = _socket_lookup(created[from_index].outputs, item.get("from_socket", {}))
        to_socket = _socket_lookup(created[to_index].inputs, item.get("to_socket", {}))
        if from_socket and to_socket:
            try:
                tree.links.new(from_socket, to_socket)
            except Exception:
                pass

    created_nodes = [node for node in created if node is not None]
    if created_nodes:
        tree.nodes.active = created_nodes[0]
    return created_nodes[0] if created_nodes else None


@lru_cache(maxsize=1)
def _asset_digest(revision, roots):
    payload = json.dumps((_asset_snapshot(revision), roots), ensure_ascii=False, sort_keys=True)
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:12]


def _asset_index_signature(roots=None) -> str:
    prefs = _preferences()
    if prefs and not prefs.scan_asset_libraries:
        return "assets-disabled"
    if roots is None:
        roots = _asset_library_roots()
    return _asset_digest(SETTINGS_STORE.refresh(_settings_path()), roots)


def _addon_version_string() -> str:
    version = globals().get("ADDON_VERSION")
    if isinstance(version, str) and version:
        return version
    info = globals().get("bl_info", {})
    value = info.get("version", ()) if isinstance(info, dict) else ()
    if value:
        return ".".join(str(part) for part in value)
    return "0.0.0"


def _search_index_cache_key(context, runtime=None, asset_roots=None) -> str:
    blender = ".".join(str(part) for part in bpy.app.version)
    tree = getattr(context.space_data, "edit_tree", None)
    capabilities = hashlib.sha256(repr(runtime if runtime is not None else node_registry.runtime_signature(tree)).encode()).hexdigest()[:16] if tree else ""
    menu_context = hashlib.sha256(repr(node_menu_search.context_signature(context)).encode()).hexdigest()[:16]
    return f"{_addon_version_string()}:{node_registry.INDEX_SCHEMA}:{blender}:{_search_language()}:{_node_tree_id(context)}:{capabilities}:{menu_context}:{_asset_index_signature(asset_roots)}"


def _entry_to_cache(entry: NodeSearchEntry) -> dict:
    return {
        "identifier": entry.identifier,
        "category": entry.category,
        "english": entry.english,
        "chinese": entry.chinese,
        "label": entry.label,
        "search_text": entry.search_text,
        "description": entry.description,
        "kind": entry.kind,
        "node_type": entry.node_type,
        "asset_path": entry.asset_path,
        "asset_name": entry.asset_name,
        "asset_color_tag": entry.asset_color_tag,
        "leaf_pinyin_compact": entry.leaf_pinyin_compact,
        "leaf_pinyin_boundaries": list(entry.leaf_pinyin_boundaries),
        "leaf_pinyin_initials": entry.leaf_pinyin_initials,
        "root_pinyin_compact": entry.root_pinyin_compact,
        "root_pinyin_boundaries": list(entry.root_pinyin_boundaries),
        "root_pinyin_initials": entry.root_pinyin_initials,
        "settings": [list(item) for item in entry.settings],
        "aliases": list(entry.aliases),
        "menu_paths": [list(row) for row in entry.menu_paths],
        "native_hidden": entry.native_hidden,
        "language": entry.language,
    }


def _entry_from_cache(item: dict) -> NodeSearchEntry | None:
    try:
        english = str(item["english"])
        chinese = str(item.get("chinese") or english)
        node_type = str(item.get("node_type", ""))
        language = str(item["language"] if "language" in item else _search_language())
        if node_type == "NodeFrame" and english == "Frame" and language == "zh_HANS":
            chinese = "框"
        raw_settings = item.get("settings", ())
        if not isinstance(raw_settings, (list, tuple)):
            return None
        settings = tuple(tuple(pair) for pair in deepcopy(raw_settings)) if raw_settings else ()
        aliases = tuple(item.get("aliases", ()))
        leaf_boundaries = tuple(item.get("leaf_pinyin_boundaries", ()))
        root_boundaries = tuple(item.get("root_pinyin_boundaries", ()))
        if (not all(isinstance(alias, str) for alias in aliases)
                or not all(isinstance(value, int) for value in leaf_boundaries + root_boundaries)):
            return None
        label = _entry_label(english, chinese)
        return NodeSearchEntry(
            identifier=str(item["identifier"]),
            category=str(item.get("category", "Node")),
            english=english,
            chinese=chinese,
            label=label,
            description=str(item.get("description", english)),
            kind=str(item.get("kind", "NODE")),
            node_type=node_type,
            asset_path=str(item.get("asset_path", "")),
            asset_name=str(item.get("asset_name", "")),
            asset_color_tag=str(item.get("asset_color_tag", "")),
            # Retain legacy metadata, but native matching no longer consumes it.
            search_text=item.get("search_text", "") if isinstance(item.get("search_text", ""), str) else "",
            settings=settings,
            aliases=aliases,
            menu_paths=tuple((str(row[0]), str(row[1]), float(row[2]))
                             for row in item.get("menu_paths", ())),
            native_hidden=bool(item.get("native_hidden", False)),
            language=language,
            leaf_pinyin_compact=str(item.get("leaf_pinyin_compact", "")),
            leaf_pinyin_boundaries=leaf_boundaries,
            leaf_pinyin_initials=str(item.get("leaf_pinyin_initials", "")),
            root_pinyin_compact=str(item.get("root_pinyin_compact", "")),
            root_pinyin_boundaries=root_boundaries,
            root_pinyin_initials=str(item.get("root_pinyin_initials", "")),
        )
    except Exception:
        return None


def _load_search_index_cache(context, cache_key=None) -> list[NodeSearchEntry] | None:
    cache_key = cache_key or _search_index_cache_key(context)
    revision = SETTINGS_STORE.refresh(_settings_path())
    memory_key = (cache_key, _display_mode(), revision)
    if memory_key in SEARCH_INDEX_ENTRY_CACHE:
        return list(SEARCH_INDEX_ENTRY_CACHE[memory_key])
    SEARCH_INDEX_MEMORY_KEYS.discard(cache_key)

    def decode(raw_entries):
        if not isinstance(raw_entries, list):
            return None
        entries = [_entry_from_cache(item) if isinstance(item, dict) else None
                   for item in raw_entries]
        return entries if all(entry is not None for entry in entries) else None

    entries = SETTINGS_STORE.derive(_settings_path(), ("search_index_cache", cache_key), decode)
    if entries:
        # Decode once per revision. Keep the previously prepared match data
        # after an unrelated settings write, but only for identical entries.
        for index, (previous, entry) in enumerate(zip(SEARCH_QUERY_ENTRIES, entries)):
            if previous == entry:
                entries[index] = previous
        if len(SEARCH_INDEX_ENTRY_CACHE) >= 12:
            SEARCH_INDEX_ENTRY_CACHE.pop(next(iter(SEARCH_INDEX_ENTRY_CACHE)))
        SEARCH_INDEX_ENTRY_CACHE[memory_key] = tuple(entries)
        SEARCH_INDEX_MEMORY_KEYS.add(cache_key)
    return entries or None


def _load_bundled_search_index(context) -> list[NodeSearchEntry] | None:
    cache_path = Path(__file__).with_name(BUNDLED_CACHE_FILENAME)
    if not cache_path.exists():
        return None

    try:
        payload = json.loads(cache_path.read_text(encoding="utf-8"))
    except Exception:
        return None

    trees = payload.get("trees") if isinstance(payload, dict) else None
    if not isinstance(trees, dict):
        return None

    raw_entries = trees.get(_node_tree_id(context))
    if not isinstance(raw_entries, list):
        return None

    entries = []
    for item in raw_entries:
        if isinstance(item, dict):
            entry = _entry_from_cache(item)
            if entry:
                entries.append(entry)
    return entries or None


def _save_search_index_cache(context, entries: list[NodeSearchEntry], cache_key=None):
    cache_key = cache_key or _search_index_cache_key(context)
    if cache_key in SEARCH_INDEX_MEMORY_KEYS:
        return

    data = _load_settings()
    cache = data.get("search_index_cache", {})
    if not isinstance(cache, dict):
        cache = {}
    cache[cache_key] = [_entry_to_cache(entry) for entry in entries]
    if len(cache) > 12:
        for key in list(cache.keys())[:-12]:
            cache.pop(key, None)
    data["search_index_cache"] = cache
    if _write_settings(data):
        SEARCH_INDEX_MEMORY_KEYS.add(cache_key)


def _save_favorites(favorites: set[str], favorite_meta: dict[str, str] | None = None, favorite_tree_meta: dict[str, set[str]] | None = None):
    data = {"favorites": sorted(favorites)}
    if favorite_meta is not None:
        data["favorite_meta"] = {key: favorite_meta[key] for key in sorted(favorite_meta)}
    if favorite_tree_meta is not None:
        data["favorite_tree_meta"] = {
            key: sorted(favorite_tree_meta[key])
            for key in sorted(favorite_tree_meta)
            if favorite_tree_meta[key]
        }
    return _update_settings(data)


def _save_shortcuts(shortcuts: list[str]):
    _save_string_list("shortcuts", shortcuts)


def _add_shortcut(identifier: str, tree_id: str = "", label: str | None = None):
    shortcuts = _load_shortcuts()
    if identifier not in shortcuts:
        shortcuts.append(identifier)
    changes = {"shortcuts": shortcuts}
    if tree_id:
        tree_meta = _load_identifier_tree_meta("shortcut_tree_meta")
        if tree_id in _valid_node_tree_ids():
            tree_meta.setdefault(identifier, set()).add(tree_id)
        changes["shortcut_tree_meta"] = {key: sorted(value) for key, value in tree_meta.items()}
    if label is not None:
        labels = _load_favorite_meta()
        labels[identifier] = label
        changes["favorite_meta"] = labels
    return _update_settings(changes)


def _remove_shortcut(identifier: str, tree_id: str = ""):
    tree_meta = _load_identifier_tree_meta("shortcut_tree_meta")
    shortcuts = _load_shortcuts()
    if tree_id and identifier in shortcuts:
        trees = set(tree_meta.get(identifier) or _available_trees_for_identifier(identifier, tree_id))
        trees.discard(tree_id)
        if trees:
            tree_meta[identifier] = trees
        else:
            tree_meta.pop(identifier, None)
            shortcuts = [item for item in shortcuts if item != identifier]
    else:
        shortcuts = [item for item in shortcuts if item != identifier]
        tree_meta.pop(identifier, None)
    changes = {"shortcuts": shortcuts,
               "shortcut_tree_meta": {key: sorted(value) for key, value in tree_meta.items()}}
    orders = _settings_value("shortcut_order_by_tree", {})
    if isinstance(orders, dict):
        for key, order in orders.items():
            if (not tree_id or key == tree_id) and isinstance(order, list) and identifier in order:
                orders[key] = [item for item in order if item != identifier]
                changes["shortcut_order_by_tree"] = orders
    return _update_settings(changes)


def _save_shortcut_order_for_tree(tree_id: str, identifiers: list[str]):
    if tree_id not in _valid_node_tree_ids():
        return
    current = _load_shortcuts_for_tree(tree_id)
    ordered = list(dict.fromkeys(item for item in identifiers if item in current))
    reordered = iter(ordered)
    # Keep unavailable shortcuts in their slots when reordering visible rows.
    updated = [next(reordered) if item in ordered else item for item in current]
    if updated == current:
        return
    orders = _settings_value("shortcut_order_by_tree", {})
    orders = dict(orders) if isinstance(orders, dict) else {}
    orders[tree_id] = updated
    _update_settings({"shortcut_order_by_tree": orders})


def _move_shortcut(identifier: str, delta: int, tree_id: str = ""):
    shortcuts = _load_shortcuts_for_tree(tree_id)
    if identifier not in shortcuts:
        return
    index = shortcuts.index(identifier)
    new_index = max(0, min(len(shortcuts) - 1, index + delta))
    if new_index == index:
        return
    shortcuts.insert(new_index, shortcuts.pop(index))
    if tree_id in _valid_node_tree_ids():
        _save_shortcut_order_for_tree(tree_id, shortcuts)
    else:
        _save_shortcuts(shortcuts)


def _remove_favorite(identifier: str, tree_id: str = ""):
    favorites = _load_favorites()
    favorite_meta = _load_favorite_meta()
    favorite_tree_meta = _load_identifier_tree_meta("favorite_tree_meta")
    if tree_id and identifier in favorites:
        trees = set(favorite_tree_meta.get(identifier) or _available_trees_for_identifier(identifier, tree_id))
        trees.discard(tree_id)
        if trees:
            favorite_tree_meta[identifier] = trees
        else:
            favorites.discard(identifier)
            favorite_meta.pop(identifier, None)
            favorite_tree_meta.pop(identifier, None)
    else:
        favorites.discard(identifier)
        favorite_meta.pop(identifier, None)
        favorite_tree_meta.pop(identifier, None)
    _save_favorites(favorites, favorite_meta, favorite_tree_meta)


def _preference_changed(_self, _context):
    _clear_search_caches()
    _save_preference_settings()


def _node_language_changed(self, context):
    global PREFERENCES_LOADING
    if not PREFERENCES_LOADING and self.search_language == "en_US":
        PREFERENCES_LOADING = True
        try:
            self.display_mode = "ENGLISH"
        finally:
            PREFERENCES_LOADING = False
    _preference_changed(self, context)


def _visual_preference_changed(_self, _context):
    TEXT_WIDTH_CACHE.clear()
    _save_preference_settings()


def _shortcut_changed(_self, _context):
    if PREFERENCES_LOADING:
        return
    _save_preference_settings()
    _schedule_keymap_refresh()


def _translation_label(text: str, translation_context: str | None = None) -> str:
    if not text:
        return text

    language = _search_language()
    cache_key = (language, text, translation_context)
    cached = TRANSLATION_LABEL_CACHE.get(cache_key)
    if cached is not None:
        return cached

    translated = node_registry.localized_label(text, translation_context, language)

    TRANSLATION_LABEL_CACHE[cache_key] = translated
    return translated


def _search_language() -> str:
    prefs = _preferences()
    return getattr(prefs, "search_language", "zh_HANS")


def _default_search_language() -> str:
    try:
        view = bpy.context.preferences.view
        if not view.use_translate_interface:
            return "en_US"
        language = view.language
        if language == "DEFAULT":
            language = bpy.app.translations.locale
        for code, _name, locales in node_registry.LANGUAGES:
            if language in (code, *locales):
                return code
    except (AttributeError, RuntimeError):
        pass
    return "en_US"


def _official_translation(text, context=None):
    return node_registry.official_label(text, context, _search_language())


# Keep enum identifiers/numeric values and Python strings alive for saved RNA
# preferences. Only the visible secondary-language labels change.
DISPLAY_MODE_ITEMS = {
    code: (("ENGLISH", "English", "Show only English names", 0),
           ("CHINESE", name, "Show selected language names where available", 1),
           ("ENGLISH_CHINESE", "English / " + name, "English names first", 2),
           ("CHINESE_ENGLISH", name + " / English", "Selected language names first", 3))
    for code, name, _locales in node_registry.LANGUAGES
}
DISPLAY_MODE_ITEMS["en_US"] = (("ENGLISH", "English", "Show only English names", 0),)
# Keep existing RNA values while presenting English first in the menu.
NODE_LANGUAGE_ITEMS = tuple(sorted(
    ((code, name, "", index) for index, (code, name, _locales) in enumerate(node_registry.LANGUAGES)),
    key=lambda item: item[0] != "en_US"))


def _display_mode_items(self, _context):
    return DISPLAY_MODE_ITEMS.get(self.search_language, DISPLAY_MODE_ITEMS["zh_HANS"])


def _ui_language() -> str:
    try:
        view = bpy.context.preferences.view
        return ui_translations.language_code(view.language, bpy.app.translations.locale,
                                             view.use_translate_interface)
    except (AttributeError, RuntimeError):
        return "en"


def _is_chinese_interface() -> bool:
    return _ui_language() == "zh"


def _ui_text(text: str) -> str:
    return UI_TEXT[_ui_language()].get(text, text)


def _social_link_labels():
    return SOCIAL_LINK_LABELS[_ui_language()]


def _display_category_label(category: str) -> str:
    if _search_language() != "zh_HANS":
        if _display_mode() == "ENGLISH":
            return category
        return " > ".join(_translation_label(part.strip()) for part in category.split(" > "))
    if not _is_chinese_interface():
        return category

    parts = [part.strip() for part in category.split(" > ") if part.strip()]
    translated_parts = []
    for part in parts:
        key = _normalize(part)
        translated_parts.append(COMPOSITOR_CATEGORY_ZH.get(key) or _translation_label(part))
    return " > ".join(translated_parts) if translated_parts else category


def _display_mode() -> str:
    if _search_language() == "en_US":
        return "ENGLISH"
    prefs = _preferences()
    return prefs.display_mode if prefs else "ENGLISH_CHINESE"


def _chinese_fuzzy_match_enabled() -> bool:
    # Temporarily disabled for the 0.9.x pinyin search work. Keep the preference
    # and implementation in place so the sparse Chinese matcher can be restored
    # without breaking existing user settings.
    return False
    # prefs = _preferences()
    # return bool(prefs and prefs.chinese_fuzzy_match)


def _category_color_mode() -> str:
    prefs = _preferences()
    return prefs.category_color_mode if prefs else "BLOCK"


def _entry_label(english: str, chinese: str) -> str:
    display_mode = _display_mode()

    if display_mode == "ENGLISH":
        return english
    if display_mode == "CHINESE" and chinese != english:
        return chinese
    if display_mode == "CHINESE_ENGLISH" and chinese != english:
        return f"{chinese} / {english}"
    if chinese != english:
        return f"{english} / {chinese}"

    return english


def _entry_primary_label(entry: NodeSearchEntry) -> str:
    display_mode = _display_mode()
    if display_mode in {"CHINESE", "CHINESE_ENGLISH"} and entry.chinese != entry.english:
        return entry.chinese
    return entry.english


def _entry_display_label(identifier: str, fallback: str = "") -> str:
    entry = NODE_ENTRY_BY_ID.get(identifier)
    if entry:
        if entry.language != _search_language():
            rna = bpy.types.Node.bl_rna_get_subclass(entry.node_type) if entry.kind == "NODE" else None
            context = getattr(rna, "translation_context", None)
            parts = entry.english.split(" > ")
            translated = [_translation_label(parts[0], context)]
            for key, _value in entry.settings:
                prop = rna.properties.get(key) if rna else None
                if prop and prop.type == 'ENUM':
                    context = prop.translation_context
            translated.extend(_translation_label(part, context) for part in parts[1:])
            return _entry_label(entry.english, " > ".join(translated))
        return _entry_label(entry.english, entry.chinese)

    label = fallback or identifier
    if (_search_language() == "zh_HANS" or _search_language() == "en_US"
            and identifier.startswith(("N_", "Z_", "O_"))) and " / " in label:
        first, second = [part.strip() for part in label.split(" / ", 1)]
        first_is_ascii = all(ord(char) < 128 for char in first)
        second_is_ascii = all(ord(char) < 128 for char in second)
        if first_is_ascii != second_is_ascii:
            english = first if first_is_ascii else second
            chinese = second if first_is_ascii else first
            return _entry_label(english, chinese)

    return label


def _settings_dict(settings: tuple[tuple[str, str], ...]) -> dict[str, str]:
    return {str(name): str(value) for name, value in settings}


def _append_category_parts(category: str, parts: list[str]) -> str:
    result = category
    existing = [part.strip() for part in category.split(" > ") if part.strip()]
    for part in parts:
        if not part:
            continue
        if existing and existing[-1] == part:
            continue
        result = f"{result} > {part}" if result else part
        existing.append(part)
    return result


def _display_parts(entry: NodeSearchEntry) -> tuple[str, str]:
    if entry.kind == "SNIPPET":
        category_parts = [part.strip() for part in entry.category.split(" > ") if part.strip()]
        if len(category_parts) >= 2:
            category = f"{_ui_text('Snippet Node')} > {_ui_text(category_parts[-1])}"
        else:
            category = _ui_text("Snippet Node")
        return category, entry.label

    category = entry.category
    english_parts = [part.strip() for part in entry.english.split(" > ") if part.strip()]
    chinese_parts = [part.strip() for part in entry.chinese.split(" > ") if part.strip()]

    if len(english_parts) <= 1:
        return category, _entry_label(entry.english, entry.chinese)

    settings = _settings_dict(entry.settings)
    category_parts = english_parts[:-1]
    chinese_label = chinese_parts[-1] if len(chinese_parts) == len(english_parts) else ""

    if entry.node_type == "ShaderNodeMix" and settings.get("data_type") == "RGBA" and "blend_type" in settings:
        category_parts = ["Mix Color"]
    elif entry.node_type == "ShaderNodeMix" and settings.get("data_type") == "RGBA" and entry.english == "Mix > Mix Color":
        return category, _entry_label("Mix Color", chinese_parts[-1] if chinese_parts else entry.chinese)
    elif entry.node_type == "ShaderNodeMix" and settings.get("data_type") in {"VECTOR", "ROTATION"}:
        category_parts = []

    category = _append_category_parts(category, category_parts)
    english = english_parts[-1]
    chinese = chinese_label or english
    return category, _entry_label(english, chinese)


def _blend_color(color: tuple[float, float, float, float], amount: float, target: tuple[float, float, float, float] = PANEL_BACKGROUND) -> tuple[float, float, float, float]:
    amount = max(0.0, min(1.0, amount))
    return (
        color[0] * amount + target[0] * (1.0 - amount),
        color[1] * amount + target[1] * (1.0 - amount),
        color[2] * amount + target[2] * (1.0 - amount),
        color[3],
    )


def _multiply_color(color: tuple[float, float, float, float], amount: float) -> tuple[float, float, float, float]:
    amount = max(0.0, min(1.0, amount))
    return (color[0] * amount, color[1] * amount, color[2] * amount, color[3])


def _entry_base_type_color(entry: NodeSearchEntry) -> tuple[float, float, float, float]:
    category_parts = [_normalize(part) for part in entry.category.split(" > ") if part.strip()]
    english_parts = [_normalize(part) for part in entry.english.split(" > ") if part.strip()]
    node_type_words = _camel_words(entry.node_type or "").split()
    keys = category_parts + english_parts + node_type_words
    first_category = category_parts[0] if category_parts else ""

    if entry.kind == "SNIPPET" and entry.node_type.startswith("Snippet:"):
        return NODE_TYPE_COLORS.get(entry.node_type.split(":", 1)[1], CATEGORY_COLOR_FALLBACK)
    if entry.node_type in {"NodeGroupInput", "NodeGroupOutput", "GeometryNodeViewer", "NodeComment"}:
        return NODE_TYPE_COLORS["output"]
    # These outputs are red when first created; Viewer and group interfaces
    # intentionally keep their neutral search colors.
    if entry.node_type in {"CompositorNodeViewer", "CompositorNodeOutputFile", "ShaderNodeOutputAOV", "ShaderNodeOutputMaterial", "ShaderNodeOutputWorld", "ShaderNodeOutputLight", "ShaderNodeOutputLineStyle", "TextureNodeViewer"}:
        return NODE_TYPE_COLORS["special_output"]
    if entry.node_type in {"GeometryNodeCurveLength", "GeometryNodeStringToCurves"}:
        return NODE_TYPE_COLORS["geometry"]
    if entry.asset_color_tag:
        tag_type = NODE_COLOR_TAG_TYPES.get(entry.asset_color_tag.upper())
        if tag_type:
            return NODE_TYPE_COLORS[tag_type]
    normalized_english = _normalize(entry.english or "")
    settings = dict(entry.settings)
    if entry.kind == "ZONE":
        if normalized_english == "simulation":
            return NODE_TYPE_COLORS["simulation"]
        if normalized_english == "for each element":
            return NODE_TYPE_COLORS["for_each"]
        if normalized_english == "closure":
            return NODE_TYPE_COLORS["closure"]
    if entry.node_type in {"GeometryNodeSimulationInput", "GeometryNodeSimulationOutput"}:
        return NODE_TYPE_COLORS["simulation"]
    if entry.node_type in {"GeometryNodeForeachGeometryElementInput", "GeometryNodeForeachGeometryElementOutput"}:
        return NODE_TYPE_COLORS["for_each"]
    if entry.node_type == "NodeEvaluateClosure" or normalized_english == "evaluate closure":
        return NODE_TYPE_COLORS["converter"]
    if normalized_english == "closure" or entry.node_type in {"NodeClosureInput", "NodeClosureOutput"}:
        return NODE_TYPE_COLORS["closure"]
    if normalized_english == "smooth by angle" or normalized_english == "get geometry bundle":
        return NODE_TYPE_COLORS["geometry"]
    if normalized_english in {"string to curve", "string to curves"}:
        return NODE_TYPE_COLORS["geometry"]
    if normalized_english == "set material index":
        return NODE_TYPE_COLORS["geometry"]
    if normalized_english == "get named grid":
        return NODE_TYPE_COLORS["geometry"]
    if normalized_english in {"shader to rgb", "blackbody", "wavelength", "rgb to bw", "alpha convert", "set alpha", "convert colorspace", "convert to display", "desaturate"}:
        return NODE_TYPE_COLORS["converter"]
    if normalized_english in {"chromatic aberration", "vignette", "radial blur"}:
        return NODE_TYPE_COLORS["compositor_distort"]
    if normalized_english in {"sepia", "color separation", "unsharp mask", "filter"}:
        return NODE_TYPE_COLORS["compositor_filter"]
    if entry.node_type in {"ShaderNodeValToRGB", "TextureNodeValToRGB"} or normalized_english == "color ramp":
        return NODE_TYPE_COLORS["converter"]
    if normalized_english in {"combine color", "separate color"}:
        return NODE_TYPE_COLORS["converter"]
    if entry.node_type in {"GeometryNodeSetGreasePencilColor", "GeometryNodeSetGreasePencilDepth", "GeometryNodeSetGreasePencilSoftness"}:
        return NODE_TYPE_COLORS["geometry"]
    if entry.node_type in {"GeometryNodeGizmoDial", "GeometryNodeGizmoLinear", "GeometryNodeGizmoTransform"}:
        return NODE_TYPE_COLORS["output"]
    if entry.node_type in {"GeometryNodeInputInstanceBounds", "GeometryNodeInstanceTransform", "GeometryNodeInputInstanceScale", "GeometryNodeEdgePathsToSelection"}:
        return NODE_TYPE_COLORS["input"]
    if normalized_english in {"instance rotation", "instance bounds", "instance transform", "instance scale", "uv tangent", "special characters"} or normalized_english.endswith("material index"):
        return NODE_TYPE_COLORS["input"]
    if normalized_english in {"pack uv islands", "uv unwrap", "index of nearest"}:
        return NODE_TYPE_COLORS["converter"]
    if normalized_english == "radial tiling":
        return NODE_TYPE_COLORS["vector"]
    if entry.node_type in {"ShaderNodeVectorRotate", "ShaderNodeVectorMath", "ShaderNodeVectorCurve", "ShaderNodeMapping", "ShaderNodeNormal", "ShaderNodeVectorTransform"}:
        return NODE_TYPE_COLORS["vector"]
    if entry.node_type in {"ShaderNodeDisplacement", "ShaderNodeVectorDisplacement"} or first_category == "displacement":
        return NODE_TYPE_COLORS["vector"]
    if entry.node_type == "ShaderNodeMix" and (settings.get("data_type") == "VECTOR" or "mix vector" in normalized_english):
        return NODE_TYPE_COLORS["vector"]
    if entry.node_type in {"FunctionNodeAlignEulerToVector", "FunctionNodeRotateVector", "FunctionNodeRotateRotation"}:
        return NODE_TYPE_COLORS["converter"]
    if first_category == "curve" and "topology" in category_parts:
        return NODE_TYPE_COLORS["input"]
    if first_category == "mesh" and "topology" in category_parts:
        return NODE_TYPE_COLORS["input"]
    if "read" in category_parts:
        return NODE_TYPE_COLORS["input"]
    if entry.node_type.startswith("CompositorNode"):
        if entry.node_type in {"CompositorNodePremulKey", "CompositorNodeSetAlpha", "CompositorNodeConvertColorSpace", "CompositorNodeConvertToDisplay", "CompositorNodeRGBToBW", "ShaderNodeBlackbody"}:
            return NODE_TYPE_COLORS["converter"]
        if entry.node_type == "CompositorNodeTrackPos":
            return NODE_TYPE_COLORS["input"]
        if entry.node_type == "CompositorNodeNormalize" or normalized_english == "normalize":
            return NODE_TYPE_COLORS["vector"]
        if entry.node_type == "CompositorNodeMask" or normalized_english == "mask":
            return NODE_TYPE_COLORS["input"]
        if entry.node_type == "CompositorNodeFlip" or normalized_english == "flip":
            return NODE_TYPE_COLORS["compositor_distort"]
        if "sensor noise" in normalized_english:
            return NODE_TYPE_COLORS["texture"]
        if normalized_english in {"sepia", "color separation", "unsharp mask"}:
            return NODE_TYPE_COLORS["compositor_filter"]
        if "posterize" in normalized_english or "adjust image" in normalized_english:
            return NODE_TYPE_COLORS["color"]
        if entry.node_type == "CompositorNodeIDMask" or normalized_english == "id mask":
            return NODE_TYPE_COLORS["converter"]
        if any(part in {"keying", "mask", "matte"} for part in category_parts):
            return NODE_TYPE_COLORS["compositor_mask"]
        if any(word in normalized_english for word in ("distortion", "aberration", "vignette", "radial")):
            return NODE_TYPE_COLORS["compositor_distort"]
        if any(part in {"distort", "tracking", "camera & lens effects", "transform"} for part in category_parts):
            return NODE_TYPE_COLORS["compositor_distort"]
        if any(part in {"filter", "creative"} for part in category_parts):
            return NODE_TYPE_COLORS["compositor_filter"]
        if first_category in {"input", "output", "color", "vector"}:
            return NODE_TYPE_COLORS[first_category]
        if first_category in {"transform"}:
            return NODE_TYPE_COLORS["compositor_distort"]
        if first_category in {"converter", "utilities"}:
            return NODE_TYPE_COLORS["converter"]
    if first_category in {"attribute", "input", "color", "output", "texture", "geometry", "vector"}:
        return NODE_TYPE_COLORS[first_category]
    if first_category in GEOMETRY_COLOR_KEYS or any(key in GEOMETRY_COLOR_KEYS for key in category_parts[:1]):
        return NODE_TYPE_COLORS["geometry"]
    if first_category in VECTOR_COLOR_KEYS or any(key in VECTOR_COLOR_KEYS for key in category_parts[:1]):
        return NODE_TYPE_COLORS["vector"]
    if first_category in CONVERTER_COLOR_KEYS or any(key in CONVERTER_COLOR_KEYS for key in keys):
        return NODE_TYPE_COLORS["converter"]
    if entry.kind == "ASSET":
        return NODE_TYPE_COLORS["none"]
    return CATEGORY_COLOR_FALLBACK


def _entry_type_colors(entry: NodeSearchEntry, active: bool = False) -> tuple[tuple[float, float, float, float], tuple[float, float, float, float]]:
    base = _entry_base_type_color(entry)
    if active and base == NODE_TYPE_COLORS["output"]:
        base = (0.32, 0.32, 0.33, 1.0)
    fill_strength = 0.58 if active else 0.16
    border_strength = 0.74 if active else 0.50
    fill_alpha = 0.92 if active else 0.64
    border_alpha = 0.92 if active else 0.82
    fill = _blend_color(base, fill_strength)
    border = _blend_color(base, border_strength)
    return (fill[0], fill[1], fill[2], fill_alpha), (border[0], border[1], border[2], border_alpha)


def _entry_display_depth(entry: NodeSearchEntry) -> int:
    category_depth = len([part for part in entry.category.split(" > ") if part.strip()])
    english_depth = len([part for part in entry.english.split(" > ") if part.strip()])
    return category_depth + max(1, english_depth)


def _token_matches_word_prefix(token: str, word: str) -> bool:
    if not token or not word:
        return False
    if word.startswith(token):
        return True
    if len(token) < 4 or word[0] != token[0]:
        return False

    position = 0
    skipped = 0
    for char in token:
        found = word.find(char, position)
        if found < 0:
            return False
        skipped += max(0, found - position)
        position = found + 1
    return skipped <= max(1, len(token) // 3)


@lru_cache(maxsize=8192)
def _search_words(text: str) -> tuple[str, ...]:
    return tuple(_normalize(text).split())


def _word_prefix_tokens_match(text: str, tokens: list[str]) -> bool:
    if not tokens:
        return False
    words = _search_words(text)
    if not words:
        return False
    return all(any(_token_matches_word_prefix(token, word) for word in words) for token in tokens)


def _whole_word_tokens_match(text: str, tokens: list[str]) -> bool:
    if not tokens:
        return False
    words = _search_words(text)
    return bool(words) and all(token in words for token in tokens)


def _ordered_chars_match(needle: str, haystack: str) -> bool:
    needle = _compact(needle)
    haystack = _compact(haystack)
    if len(needle) < 4 or not haystack:
        return False
    position = 0
    skipped = 0
    for char in needle:
        found = haystack.find(char, position)
        if found < 0:
            return False
        skipped += max(0, found - position)
        position = found + 1
    return skipped <= max(4, len(needle) * 2)


def _path_without_leaf(entry: NodeSearchEntry) -> str:
    english_parts = [part.strip() for part in entry.english.split(" > ") if part.strip()]
    if len(english_parts) > 1:
        return " > ".join(english_parts[:-1])
    return entry.english


def _pinyin_text_for_parts(parts: list[str]) -> str:
    return _normalize(" ".join(_pinyin_search_text(part) for part in parts if part))


def _pinyin_profile_for_parts(parts: list[str]) -> tuple[str, tuple[int, ...], str, str]:
    text = " ".join(part for part in parts if part)
    return _pinyin_profile(text)


def _pinyin_match_level(query: str, compact: str, boundaries: tuple[int, ...], initials: str) -> int:
    compact_query = query.replace(" ", "")
    if not compact_query or not compact:
        return 0
    if compact == compact_query:
        return 5
    if initials and compact_query == initials:
        return 4
    if len(compact_query) >= 3 and compact.startswith(compact_query) and len(compact_query) in boundaries:
        return 4
    if len(compact_query) >= 4:
        start = compact.find(compact_query)
        while start >= 0:
            if (not start or start in boundaries[:-1]) and start + len(compact_query) in boundaries:
                return 3
            start = compact.find(compact_query, start + 1)
    if len(compact_query) >= 4 and compact.startswith(compact_query) and not _is_complete_pinyin_sequence(compact_query):
        return 3
    if len(compact_query) >= 2 and compact.startswith(compact_query):
        return 2
    if len(compact_query) >= 2 and initials and initials.startswith(compact_query):
        return 2
    return 0


@lru_cache(maxsize=1)
def _pinyin_syllable_set() -> set[str]:
    return {value for value in PINYIN_CHAR_TABLE.values() if value} | {value for _start, value in PINYIN_GBK_RANGES if value}


def _is_complete_pinyin_sequence(text: str) -> bool:
    compact = text.replace(" ", "")
    if not compact:
        return False
    cached = PINYIN_SEQUENCE_CACHE.get(compact)
    if cached is not None:
        return cached
    syllables = _pinyin_syllable_set()
    reachable = [False] * (len(compact) + 1)
    reachable[0] = True
    for start in range(len(compact)):
        if not reachable[start]:
            continue
        for end in range(start + 1, min(len(compact), start + 6) + 1):
            if compact[start:end] in syllables:
                reachable[end] = True
    PINYIN_SEQUENCE_CACHE[compact] = reachable[-1]
    return reachable[-1]


def _is_plain_ascii_query(query: str) -> bool:
    compact = query.replace(" ", "")
    return bool(compact and re.fullmatch(r"[a-z0-9]+", compact))


def _prepare_match_data(entry: NodeSearchEntry) -> dict:
    # Entries are immutable. Only query-independent text belongs in this cache;
    # favorites, preferences and match scores are evaluated for each search.
    english = _normalize(entry.english)
    chinese = _normalize(entry.chinese)
    english_parts = [_normalize(part) for part in entry.english.split(" > ") if part.strip()]
    chinese_parts = [_normalize(part) for part in entry.chinese.split(" > ") if part.strip()]
    category_parts = [_normalize(part) for part in entry.category.split(" > ") if part.strip()]
    category_text = _normalize(entry.category)
    category_chinese_parts = [COMPOSITOR_CATEGORY_ZH.get(part, "") for part in category_parts]
    category_chinese_text = _normalize(" ".join(part for part in category_chinese_parts if part))
    category_pinyin_text = _normalize(" ".join(_pinyin_search_text(part) for part in category_chinese_parts if part))
    leaf_parts = [parts[-1] for parts in (english_parts, chinese_parts) if parts]
    leaf_parts.extend(_normalize(alias) for alias in entry.aliases)
    root_parts = [parts[0] for parts in (english_parts, chinese_parts) if len(parts) > 1]
    compact_leaf_parts = [part.replace(" ", "") for part in leaf_parts]
    return {
        "english": english, "chinese": chinese,
        "english_parts": english_parts, "chinese_parts": chinese_parts,
        "category_parts": category_parts, "category_text": category_text,
        "category_chinese_text": category_chinese_text,
        "category_pinyin_text": category_pinyin_text,
        "leaf_parts": leaf_parts, "root_parts": root_parts,
        "compact_leaf_parts": compact_leaf_parts,
        "path_text": " ".join([entry.category, entry.english]),
        "root_text": _path_without_leaf(entry),
        "leaf_profiles": ([_pinyin_profile_for_parts([alias]) for alias in entry.aliases]
                          + _alternate_pinyin_profiles(" ".join(chinese_parts[-1:]))),
        "root_profiles": _alternate_pinyin_profiles(" ".join(chinese_parts[:-1])),
    }


def _query_match_parts(entry: NodeSearchEntry, query: str):
    query = _normalize(query)
    tokens = query.split()
    data = entry._match_data
    english, chinese = data["english"], data["chinese"]
    english_parts, chinese_parts = data["english_parts"], data["chinese_parts"]
    category_parts, category_text = data["category_parts"], data["category_text"]
    category_chinese_text = data["category_chinese_text"]
    category_pinyin_text = data["category_pinyin_text"]
    leaf_parts, root_parts = data["leaf_parts"], data["root_parts"]
    compact_leaf_parts = data["compact_leaf_parts"]
    compact_query = query.replace(" ", "")
    category_match = bool(query and (
        query in category_parts
        or any(part.startswith(query) for part in category_parts)
        or (category_chinese_text and (query in category_chinese_text or any(part.startswith(query) for part in category_chinese_text.split())))
        or (tokens and category_pinyin_text and all(len(token) >= 3 and token in category_pinyin_text for token in tokens))
        or _word_prefix_tokens_match(category_text, tokens)
        or (tokens and all(len(token) >= 4 and token in category_text for token in tokens))
    ))
    leaf_exact = any(part == query for part in leaf_parts)
    leaf_prefix = any(part.startswith(query) for part in leaf_parts)
    contains_threshold = 2 if re.search(r"[\u4e00-\u9fff]", query) else 4
    leaf_contains = any(query in part for part in leaf_parts) if len(query) >= contains_threshold else False
    leaf_compact_exact = bool(compact_query and any(part == compact_query for part in compact_leaf_parts))
    leaf_compact_prefix = bool(compact_query and any(part.startswith(compact_query) for part in compact_leaf_parts))
    leaf_compact_contains = bool(len(compact_query) >= contains_threshold and any(compact_query in part for part in compact_leaf_parts))
    root_exact = any(part == query for part in root_parts)
    leaf_word_match = any(_word_prefix_tokens_match(part, tokens) for part in leaf_parts)
    leaf_whole_word_match = any(_whole_word_tokens_match(part, tokens) for part in leaf_parts)
    path_word_match = _word_prefix_tokens_match(data["path_text"], tokens)
    root_word_match = _word_prefix_tokens_match(data["root_text"], tokens)
    leaf_pinyin_level = _pinyin_match_level(
        compact_query,
        entry.leaf_pinyin_compact,
        entry.leaf_pinyin_boundaries,
        entry.leaf_pinyin_initials,
    )
    for compact, boundaries, initials, _search_text in data["leaf_profiles"]:
        leaf_pinyin_level = max(leaf_pinyin_level, _pinyin_match_level(compact_query, compact, boundaries, initials))
    root_pinyin_level = _pinyin_match_level(
        compact_query,
        entry.root_pinyin_compact,
        entry.root_pinyin_boundaries,
        entry.root_pinyin_initials,
    )
    for compact, boundaries, initials, _search_text in data["root_profiles"]:
        root_pinyin_level = max(root_pinyin_level, _pinyin_match_level(compact_query, compact, boundaries, initials))
    leaf_pinyin_match = leaf_pinyin_level >= 4
    root_pinyin_match = root_pinyin_level >= 4
    if _chinese_fuzzy_match_enabled():
        chinese_search_text = _make_chinese_search_text(entry.chinese, entry.label)
        ordered_leaf_match = any(_ordered_chars_match(query, part) for part in chinese_parts[-1:])
        ordered_search_match = _ordered_chars_match(query, chinese_search_text)
    else:
        ordered_leaf_match = False
        ordered_search_match = False
    is_primary = len(english_parts) <= 1
    return {
        "english": english,
        "chinese": chinese,
        "english_parts": english_parts,
        "chinese_parts": chinese_parts,
        "category_parts": category_parts,
        "leaf_parts": leaf_parts,
        "root_parts": root_parts,
        "category_match": category_match,
        "leaf_exact": leaf_exact,
        "leaf_prefix": leaf_prefix,
        "leaf_contains": leaf_contains,
        "leaf_compact_exact": leaf_compact_exact,
        "leaf_compact_prefix": leaf_compact_prefix,
        "leaf_compact_contains": leaf_compact_contains,
        "leaf_pinyin_match": leaf_pinyin_match,
        "leaf_pinyin_level": leaf_pinyin_level,
        "root_pinyin_match": root_pinyin_match,
        "root_pinyin_level": root_pinyin_level,
        "leaf_word_match": leaf_word_match,
        "leaf_whole_word_match": leaf_whole_word_match,
        "path_word_match": path_word_match,
        "root_word_match": root_word_match,
        "ordered_leaf_match": ordered_leaf_match,
        "ordered_search_match": ordered_search_match,
        "root_exact": root_exact,
        "is_primary": is_primary,
    }




def _node_tree_allows_node(context, node_type: str) -> bool:
    space = context.space_data
    node_tree = getattr(space, "edit_tree", None)
    if not node_tree:
        return False

    return node_type in node_registry.inventory(node_tree)


def _node_type_exists_in_current_blender(node_type: str) -> bool:
    return bpy.types.Node.bl_rna_get_subclass(node_type) is not None or getattr(bpy.types, node_type, None) is not None


def _entry_available_in_current_blender(context, entry: NodeSearchEntry, capabilities=None) -> bool:
    if entry.kind == "ASSET":
        return not entry.asset_path or Path(entry.asset_path).is_file()
    if entry.kind == "ZONE":
        settings = dict(entry.settings)
        if capabilities is not None:
            return all(settings.get(key, "") in capabilities
                       for key in ("input_node_type", "output_node_type"))
        return all(_node_tree_allows_node(context, settings.get(key, ""))
                   for key in ("input_node_type", "output_node_type"))
    if entry.kind == "ACTION":
        if entry.node_type != "node.add_typed_bundle":
            return False
        try:
            bpy.ops.node.add_typed_bundle.get_rna_type()
        except (AttributeError, RuntimeError):
            return False
        return "NodeCombineBundle" in (capabilities if capabilities is not None else
                                       node_registry.inventory(context.space_data.edit_tree))
    if entry.kind != "NODE":
        return True
    if capabilities is not None:
        return entry.node_type in capabilities
    return _node_tree_allows_node(context, entry.node_type)


def _is_redundant_mix_color_entry(entry: NodeSearchEntry) -> bool:
    if entry.node_type != "ShaderNodeMix":
        return False
    settings = dict(entry.settings)
    return settings.get("data_type") == "RGBA" and settings.get("blend_type") == "MIX"


def _iter_node_classes():
    global NODE_CLASS_CACHE

    signature = node_registry.registration_signature()
    if NODE_CLASS_CACHE is not None and NODE_CLASS_CACHE[0] == signature:
        yield from NODE_CLASS_CACHE[1]
        return

    classes = list(node_registry.node_classes())

    NODE_CLASS_CACHE = (signature, classes)
    yield from classes


def _node_menu_script_paths(context) -> list[Path]:
    menu_files = {
        "GeometryNodeTree": {"node_add_menu.py", "node_add_menu_geometry.py"},
        "ShaderNodeTree": {"node_add_menu.py", "node_add_menu_shader.py"},
        "CompositorNodeTree": {"node_add_menu.py", "node_add_menu_compositor.py"},
        "TextureNodeTree": {"node_add_menu.py", "node_add_menu_texture.py"},
    }
    tree = getattr(getattr(context, "space_data", None), "edit_tree", None)
    allowed_names = menu_files.get(getattr(tree, "bl_idname", ""), {"node_add_menu.py"})
    paths = []

    for resource_type in ("LOCAL", "SYSTEM", "USER"):
        try:
            resource_path = Path(bpy.utils.resource_path(resource_type))
        except Exception:
            continue

        ui_path = resource_path / "scripts/startup/bl_ui"
        if ui_path.exists():
            paths.extend(path for path in sorted(ui_path.glob("node_add_menu*.py")) if path.name in allowed_names)

    return paths


def _constant_string(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _constant_string_list(node) -> list[str]:
    if not isinstance(node, (ast.List, ast.Tuple)):
        return []
    values = []
    for item in node.elts:
        value = _constant_string(item)
        if value:
            values.append(value)
    return values


def _class_string_assignment(class_node: ast.ClassDef, name: str) -> str | None:
    for item in class_node.body:
        if not isinstance(item, ast.Assign):
            continue
        if not any(isinstance(target, ast.Name) and target.id == name for target in item.targets):
            continue
        value = _constant_string(item.value)
        if value:
            return value
    return None


def _call_keyword_string(node: ast.Call, name: str) -> str | None:
    for keyword in node.keywords:
        if keyword.arg == name:
            return _constant_string(keyword.value)
    return None


def _shader_mix_label_settings(label: str | None) -> tuple[str, tuple[tuple[str, str], ...]]:
    if label == "Mix Color":
        return label, (("data_type", "RGBA"),)
    if label == "Mix Vector":
        return label, (("data_type", "VECTOR"),)
    if label == "Mix Rotation":
        return label, (("data_type", "ROTATION"),)
    return "", ()


def _category_from_menu_path(menu_path: str | None) -> str | None:
    if not menu_path:
        return None
    parts = [part.strip() for part in menu_path.split("/") if part.strip()]
    return " > ".join(parts) if parts else None


def _category_from_class_name(name: str) -> str:
    if name in {"NodeMenu", "Menu"} or not name.startswith("NODE_MT_"):
        return ""

    text = name
    for prefix in ("NODE_MT_gn_", "NODE_MT_shader_node_", "NODE_MT_compositor_node_", "NODE_MT_texture_node_", "NODE_MT_category_", "NODE_MT_"):
        if text.startswith(prefix):
            text = text[len(prefix):]
            break
    text = re.sub(r"_base$", "", text)
    tokens = [token for token in text.split("_") if token not in {"node", "nodes", "all", "category"}]
    if not tokens:
        return "Node"

    labels = {
        "gn": "Geometry",
        "uv": "UV",
    }
    return " > ".join(labels.get(token, token.replace("and", "&").title()) for token in tokens)


def _fallback_category_for_node_type(node_type: str, english: str = "") -> str:
    if not node_type.startswith("CompositorNode"):
        return "Node"

    name = _normalize(" ".join([node_type, english]))
    if any(key in name for key in ("viewer", "output", "composite", "file output")):
        return "Output"
    if any(key in name for key in ("image", "movie", "mask", "render layers", "scene time", "time", "rgb", "value", "texture", "normal", "bokeh")):
        return "Input"
    if any(key in name for key in ("rotate", "scale", "translate", "transform", "flip", "crop", "corner pin", "plane track", "map uv", "stabilize")):
        return "Transform"
    if any(key in name for key in ("color", "hue", "saturation", "bright", "contrast", "exposure", "tonemap", "invert", "rgb curves")):
        return "Color"
    if any(key in name for key in ("key", "matte", "cryptomatte")):
        return "Keying"
    if any(key in name for key in ("blur", "glare", "filter", "denoise", "despeckle", "dilate", "erode", "inpaint", "kuwahara", "anti alias", "convolve")):
        return "Filter"
    if any(key in name for key in ("convert", "combine", "separate", "alpha", "zcombine", "switch", "mix")):
        return "Converter"
    return "Compositor"


COMPOSITOR_MANUAL_ENTRIES = (
    ("CompositorNodeFilter", "Filter", "Filter", "滤镜（过滤）"),
    ("CompositorNodeGlare", "Filter", "Glare", "眩光"),
    ("CompositorNodeSepia", "Filter", "Sepia", "棕色调"),
    ("CompositorNodeColorSeparation", "Filter", "Color Separation", "色彩分离"),
    ("CompositorNodeUnsharpMask", "Filter", "Unsharp Mask", "反遮罩锐化"),
    ("CompositorNodeSunBeams", "Filter", "Sun Beams", "日光束"),
    ("CompositorNodeKuwahara", "Creative", "Kuwahara", "Kuwahara桑原滤镜"),
    ("CompositorNodePixelate", "Creative", "Pixelate", "像素化"),
    ("CompositorNodePosterize", "Creative", "Posterize", "色调分离"),
    ("CompositorNodeAdjustImage", "Creative", "Adjust Image", "调整图像"),
    ("CompositorNodeChromaticAberration", "Camera & Lens Effects", "Chromatic Aberration", "色差"),
    ("CompositorNodeRadialBlur", "Camera & Lens Effects", "Radial Blur", "迳向"),
    ("CompositorNodeVignette", "Camera & Lens Effects", "Vignette", "暗角"),
    ("CompositorNodeSensorNoise", "Camera & Lens Effects", "Sensor Noise", "传感器噪点"),
    ("CompositorNodeRetime", "Transform", "Retime", "重定时"),
)


def _enum_items_for_node_property(node_type: str, property_name: str):
    node_cls = getattr(bpy.types, node_type, None)
    if not node_cls:
        return

    try:
        prop = node_cls.bl_rna.properties[property_name]
    except Exception:
        return

    translation_context = getattr(prop, "translation_context", None)
    for item in prop.enum_items_static:
        english = item.name
        chinese = _translation_label(english, translation_context)
        yield item.identifier, english, chinese


def _iter_menu_entries(context):
    tree_id = getattr(getattr(getattr(context, "space_data", None), "edit_tree", None), "bl_idname", "")
    if tree_id in MENU_ENTRY_CACHE:
        yield from MENU_ENTRY_CACHE[tree_id]
        return

    seen = set()
    entries = []

    def add_entry(node_type, category, variant_label, variant_chinese, settings):
        entries.append((node_type, category, variant_label, variant_chinese, tuple(settings)))

    for path in _node_menu_script_paths(context):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except Exception:
            continue

        for class_node in (node for node in ast.walk(tree) if isinstance(node, ast.ClassDef)):
            category = _category_from_menu_path(_class_string_assignment(class_node, "menu_path")) or _category_from_class_name(class_node.name)
            if not category:
                continue

            for node in ast.walk(class_node):
                if not isinstance(node, ast.Call):
                    continue

                func = node.func
                if not isinstance(func, ast.Attribute):
                    continue

                if func.attr in {"add_color_mix_node", "color_mix_node"}:
                    key = ("ShaderNodeMix", (), category)
                    if key not in seen:
                        seen.add(key)
                        add_entry("ShaderNodeMix", category, "Mix Color", _translation_label("Mix Color"), (("data_type", "RGBA"),))
                    for item_identifier, item_english, item_chinese in _enum_items_for_node_property("ShaderNodeMix", "blend_type"):
                        settings = (("data_type", "RGBA"), ("blend_type", item_identifier))
                        key = ("ShaderNodeMix", settings, category)
                        if key in seen:
                            continue
                        seen.add(key)
                        add_entry("ShaderNodeMix", category, item_english, item_chinese, settings)
                    continue

                if func.attr not in {"node_operator", "node_operator_with_outputs", "node_operator_with_searchable_enum", "node_operator_with_searchable_enum_socket"}:
                    continue

                candidates = [_constant_string(arg) for arg in node.args]
                node_type = next((candidate for candidate in candidates if candidate and "Node" in candidate), None)
                if not node_type:
                    continue

                variant_label = ""
                base_settings = ()
                if node_type == "ShaderNodeMix" and func.attr == "node_operator":
                    variant_label, base_settings = _shader_mix_label_settings(_call_keyword_string(node, "label"))

                key = (node_type, base_settings, category)
                if key not in seen:
                    seen.add(key)
                    add_entry(node_type, category, variant_label, _translation_label(variant_label) if variant_label else "", base_settings)

                if func.attr == "node_operator_with_outputs":
                    output_names = []
                    for arg in node.args:
                        output_names.extend(_constant_string_list(arg))
                    for output_name in output_names:
                        settings = (("visible_output", output_name),)
                        key = (node_type, settings, category)
                        if key in seen:
                            continue
                        seen.add(key)
                        add_entry(node_type, category, output_name, _translation_label(output_name), settings)
                    continue

                if func.attr == "node_operator_with_searchable_enum_socket":
                    socket_name = next((value for value in candidates if value and value != node_type and "Node" not in value), "")
                    for arg in node.args:
                        for enum_name in _constant_string_list(arg):
                            settings = ((f"inputs[{json.dumps(socket_name)}].default_value", enum_name),)
                            key = (node_type, settings, category)
                            if key not in seen:
                                seen.add(key)
                                add_entry(node_type, category, enum_name, _translation_label(enum_name), settings)
                    continue
                if func.attr != "node_operator_with_searchable_enum":
                    continue

                property_name = next(
                    (
                        candidate
                        for candidate in candidates
                        if candidate and candidate != node_type and "Node" not in candidate
                    ),
                    "",
                )
                if not property_name:
                    continue

                for item_identifier, item_english, item_chinese in _enum_items_for_node_property(node_type, property_name):
                    settings = ((property_name, item_identifier),)
                    key = (node_type, settings, category)
                    if key in seen:
                        continue
                    seen.add(key)
                    add_entry(node_type, category, item_english, item_chinese, settings)

    MENU_ENTRY_CACHE[tree_id] = entries
    yield from entries


def _built_in_asset_node_directories() -> list[Path]:
    directories = []
    for resource_type in ("LOCAL", "SYSTEM", "USER"):
        try:
            resource_path = Path(bpy.utils.resource_path(resource_type))
        except Exception:
            continue

        nodes_dir = resource_path / "datafiles/assets/nodes"
        if nodes_dir.exists():
            directories.append(nodes_dir)
    return directories


def _asset_library_roots() -> tuple:
    roots = []
    try:
        for library in bpy.context.preferences.filepaths.asset_libraries:
            if not library.path:
                continue
            library_path = Path(bpy.path.abspath(library.path)).resolve()
            available = getattr(library, "is_available", None)
            enabled = available() if callable(available) else getattr(library, "enabled", True)
            roots.append((str(library_path), bool(enabled)))
    except Exception:
        pass
    return tuple(sorted(roots))


def _external_asset_node_directories() -> list[Path]:
    return [Path(path) for path, enabled in _asset_library_roots()
            if enabled and Path(path).is_dir()]


def _asset_library_path_available(path: Path, roots: tuple) -> bool:
    matches = [enabled for root, enabled in roots if path.is_relative_to(root)]
    return not matches or any(matches)


def _asset_category_from_catalog(catalog_name: str, blend_path: Path) -> str:
    if catalog_name.strip().lower() == "instances":
        return "Instance"

    if catalog_name:
        normalized = catalog_name.replace("-", " > ").replace("/", " > ")
        parts = [part.strip() for part in normalized.split(">") if part.strip()]
        if parts:
            return " > ".join(parts)

    stem = blend_path.stem.replace("_nodes_essentials", "").replace("_", " ").strip().title()
    return stem or "Asset"


def _asset_category_from_color_tag(color_tag: str) -> str:
    tag_type = NODE_COLOR_TAG_TYPES.get(str(color_tag or "").upper())
    if not tag_type or tag_type == "none":
        return ""
    return {"compositor_filter": "Filter", "compositor_mask": "Matte",
            "compositor_distort": "Distort"}.get(tag_type, tag_type.title())


def _is_hidden_asset_name(name: str) -> bool:
    return str(name or "").strip().startswith(".")


@lru_cache(maxsize=128)
def _asset_catalog_paths(path: str, modified: int) -> dict[str, str]:
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        return {}
    catalogs = {}
    for line in lines:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        parts = line.split(":", 2)
        if len(parts) == 3:
            catalogs[parts[0].strip()] = parts[1].strip()
    return catalogs


def _asset_catalog_path(blend_path: Path, catalog_id: str) -> str:
    for parent in blend_path.parents:
        path = parent / "blender_assets.cats.txt"
        try:
            modified = path.stat().st_mtime_ns
        except OSError:
            continue
        value = _asset_catalog_paths(str(path), modified).get(catalog_id)
        if value:
            return value
    return ""


def _asset_search_catalog(item: dict) -> str:
    if item.get("catalog_path"):
        return item["catalog_path"]
    # Pre-schema-5 asset snapshots discarded the catalog and retained only
    # the display category. Repair their path in memory, preserving saved IDs.
    catalog = item.get("menu_catalog") or item.get("category") or "Unassigned"
    if catalog == "Instance":
        return "Instances"
    return catalog.replace(" > ", "/").replace("-", "/")


def _read_asset_node_groups(blend_path: Path) -> list[dict]:
    previous_groups = set(bpy.data.node_groups)
    loaded_groups = []
    try:
        with bpy.data.libraries.load(str(blend_path), assets_only=True) as (data_from, data_to):
            names = list(getattr(data_from, "node_groups", ()))
            data_to.node_groups = list(names)
            loaded_groups = data_to.node_groups
    except TypeError:
        try:
            with bpy.data.libraries.load(str(blend_path)) as (data_from, data_to):
                names = list(getattr(data_from, "node_groups", ()))
                data_to.node_groups = list(names)
                loaded_groups = data_to.node_groups
        except Exception:
            return []
    except Exception:
        return []

    entries = []
    for original_name, node_group in zip(names, loaded_groups):
        if not node_group:
            continue
        if _is_hidden_asset_name(node_group.name):
            continue
        asset_data = getattr(node_group, "asset_data", None)
        catalog_name = str(getattr(asset_data, "catalog_simple_name", "") or "") if asset_data else ""
        description = str(getattr(asset_data, "description", "") or "") if asset_data else ""
        color_tag = str(getattr(node_group, "color_tag", "") or "")
        entries.append({
            "path": str(blend_path),
            "name": original_name,
            "category": _asset_category_from_catalog(catalog_name, blend_path),
            "menu_catalog": catalog_name,
            "catalog_path": _asset_catalog_path(blend_path, str(asset_data.catalog_id)) if asset_data else "",
            "color_tag": color_tag,
            "description": description,
            "tree_type": str(getattr(node_group, "bl_idname", "") or ""),
        })

    for node_group in set(bpy.data.node_groups) - previous_groups:
        if node_group:
            try:
                bpy.data.node_groups.remove(node_group)
            except Exception:
                pass

    return entries


def _iter_asset_blend_paths(directories: list[Path]):
    for nodes_dir in directories:
        try:
            yield from sorted(nodes_dir.rglob("*.blend"))
        except Exception:
            continue


def _scan_asset_node_groups(directories: list[Path]) -> list[dict]:
    seen = set()
    entries = []

    for blend_path in _iter_asset_blend_paths(directories):
        for item in _read_asset_node_groups(blend_path):
            key = (item["path"], item["name"])
            if key in seen:
                continue
            seen.add(key)
            entries.append(item)

    return entries


def _background_asset_index_step():
    global BACKGROUND_ASSET_INDEX
    state = BACKGROUND_ASSET_INDEX
    if not state:
        return None

    deadline = time.monotonic() + 0.012
    processed = 0
    while time.monotonic() < deadline and processed < 1:
        try:
            blend_path = next(state["paths"])
        except StopIteration:
            _save_asset_index(state["entries"])
            _clear_search_caches()
            BACKGROUND_ASSET_INDEX = None
            return None

        for item in _read_asset_node_groups(blend_path):
            key = (item["path"], item["name"])
            if key in state["seen"]:
                continue
            state["seen"].add(key)
            state["entries"].append(item)
        processed += 1

    return 0.75


def _start_background_asset_index():
    global BACKGROUND_ASSET_INDEX
    prefs = _preferences()
    if prefs and not prefs.scan_asset_libraries:
        return

    directories = _built_in_asset_node_directories() + _external_asset_node_directories()
    if not directories:
        return

    BACKGROUND_ASSET_INDEX = {
        "paths": iter(_iter_asset_blend_paths(directories)),
        "entries": [],
        "seen": set(),
    }
    try:
        bpy.app.timers.register(_background_asset_index_step, first_interval=3.0)
    except Exception:
        pass


def _refresh_asset_index() -> int:
    global BACKGROUND_ASSET_INDEX
    BACKGROUND_ASSET_INDEX = None
    directories = _built_in_asset_node_directories() + _external_asset_node_directories()
    entries = _scan_asset_node_groups(directories)
    _save_asset_index(entries)
    _clear_search_caches()
    return len(entries)


def _asset_file_checker(roots):
    # The cache lives only for one open. A single .blend may contribute
    # hundreds of rows; its availability can change before the next open.
    @lru_cache(maxsize=None)
    def available(path):
        file = Path(path)
        return file.is_file() and (not roots or _asset_library_path_available(file.resolve(), roots))
    return available


def _iter_asset_node_groups(available=None, tree_id=None):
    prefs = _preferences()
    if prefs and not prefs.scan_asset_libraries:
        return

    if available is None:
        available = _asset_file_checker(_asset_library_roots())
    for item in _load_asset_index():
        if tree_id and item.get("tree_type") and item["tree_type"] != tree_id:
            continue
        if available(item["path"]):
            yield Path(item["path"]), item


def _make_english_search_text(english: str, node_type: str = "") -> str:
    pieces = [
        english,
        english.replace(" ", ""),
        _camel_words(node_type),
    ]
    return _normalize(" ".join(piece for piece in pieces if piece))


def _make_chinese_search_text(chinese: str, label: str) -> str:
    pieces = [
        chinese,
        label,
        chinese.replace(" ", ""),
        _pinyin_search_text(chinese),
        _pinyin_search_text(label),
    ]
    return _normalize(" ".join(piece for piece in pieces if piece))


def _make_search_text(english: str, chinese: str, label: str, node_type: str) -> str:
    pieces = [
        _make_english_search_text(english, node_type),
        _make_chinese_search_text(chinese, label),
    ]
    return _normalize(" ".join(piece for piece in pieces if piece))


def _rebuild_search_entries(context):
    NODE_SEARCH_ENTRIES.clear()
    NODE_ENTRY_BY_ID.clear()
    tree = getattr(context.space_data, "edit_tree", None)
    runtime = node_registry.runtime_signature(tree) if tree else None
    capabilities = node_registry.inventory(tree, runtime) if tree else {}
    asset_roots = _asset_library_roots()
    cache_key = _search_index_cache_key(context, runtime, asset_roots)
    file_available = _asset_file_checker(asset_roots)

    language = _search_language()
    seen_keys = set()
    menu_paths = None
    menu_details = {}

    def ensure_menus():
        nonlocal menu_paths
        if menu_paths is None:
            menu_paths, errors = node_menu_search.collect(context, _official_translation,
                                                          details=menu_details)
            if errors:
                print("Node Console: some official menus could not be indexed:", errors)
                menu_details["excluded_types"] = set()

    def add_entry(entry: NodeSearchEntry, prepared=False):
        if entry.kind == "ASSET" and entry.asset_path:
            if not file_available(entry.asset_path):
                return
        elif not _entry_available_in_current_blender(context, entry, capabilities):
            return
        if _is_redundant_mix_color_entry(entry):
            return
        if entry.kind == "ASSET":
            aliases = node_registry.search_aliases(entry.english, language)
            if aliases != entry.aliases:
                entry = replace(entry, aliases=aliases)
            previous = NODE_ENTRY_BY_ID.get(entry.identifier)
            if previous and (previous.asset_path, previous.asset_name) != (entry.asset_path, entry.asset_name):
                identity = json.dumps([entry.asset_path, entry.asset_name], ensure_ascii=False)
                entry = replace(entry, identifier=entry.identifier + "_" + hashlib.sha256(identity.encode()).hexdigest()[:16])
        if entry.kind == "NODE" and not prepared:
            # Older seed/cache entries predate these color categories. Read
            # their real tag without replacing historical variant/zone colors.
            native_tag = capabilities[entry.node_type]['color_tag']
            if native_tag in {"SHADER", "SCRIPT"}:
                entry = replace(entry, asset_color_tag=native_tag)
            rna = bpy.types.Node.bl_rna_get_subclass(entry.node_type)
            parts = entry.english.split(" > ")
            chinese_parts = [_translation_label(parts[0], getattr(rna, "translation_context", None))]
            enum_context = None
            for name, _value in entry.settings:
                prop = rna.properties.get(name) if rna else None
                if prop and prop.type == 'ENUM':
                    enum_context = prop.translation_context
            for part in parts[1:]:
                chinese_parts.append(_translation_label(part, enum_context))
            chinese = " > ".join(chinese_parts)
            if language == "zh_HANS" and chinese == entry.english and entry.chinese != entry.english:
                chinese = entry.chinese
            label = _entry_label(entry.english, chinese)
            aliases = list(entry.aliases) if language == "zh_HANS" else []
            aliases.extend(node_registry.search_aliases(parts[-1], language))
            if language == "zh_HANS" and chinese != entry.chinese:
                aliases.append(entry.chinese.split(" > ")[-1])
            entry = replace(entry, chinese=chinese, label=label, language=language,
                            aliases=tuple(dict.fromkeys(aliases)),
                            leaf_pinyin_compact="", root_pinyin_compact="",
                            leaf_pinyin_boundaries=(), root_pinyin_boundaries=(),
                            leaf_pinyin_initials="", root_pinyin_initials="")
        if not prepared and entry.kind in {"NODE", "ZONE", "ACTION"}:
            ensure_menus()
            if entry.kind == "ZONE":
                settings = dict(entry.settings)
                key = ("ZONE", settings.get("input_node_type"), settings.get("output_node_type"))
            elif entry.kind == "ACTION":
                key = ("ACTION", entry.node_type)
            else:
                key = node_menu_search.semantic_key(entry.node_type, entry.settings)
            entry = replace(entry, menu_paths=menu_paths.get(key, ()),
                            native_hidden=entry.node_type in menu_details.get("excluded_types", ()))
        # Live groups are recreated on every open, unlike disk-backed rows.
        index = len(NODE_SEARCH_ENTRIES)
        if not prepared and index < len(SEARCH_QUERY_ENTRIES):
            previous = SEARCH_QUERY_ENTRIES[index]
            if previous is not entry and previous == entry:
                entry = previous
        NODE_SEARCH_ENTRIES.append(entry)
        NODE_ENTRY_BY_ID[entry.identifier] = entry

    def remember_key(entry: NodeSearchEntry):
        if entry.kind == "NODE":
            seen_keys.add((entry.node_type, tuple(entry.settings)))
        elif entry.kind == "ASSET" and entry.asset_path:
            seen_keys.add(("ASSET", entry.asset_path, entry.asset_name))

    def add_local_groups():
        space = context.space_data
        edit_tree = getattr(space, "edit_tree", None)
        if not edit_tree:
            return

        for node_group in bpy.data.node_groups:
            if node_group == edit_tree or node_group.bl_idname != edit_tree.bl_idname:
                continue
            asset_name = node_group.name
            if _is_hidden_asset_name(asset_name):
                continue
            key = ("LOCAL_GROUP", asset_name)
            if key in seen_keys:
                continue
            seen_keys.add(key)
            asset_data = getattr(node_group, "asset_data", None)
            catalog_name = str(getattr(asset_data, "catalog_simple_name", "") or "") if asset_data else ""
            color_tag = str(getattr(node_group, "color_tag", "") or "")
            category = (
                _asset_category_from_catalog(catalog_name, Path(asset_name))
                if catalog_name
                else _asset_category_from_color_tag(color_tag) or "Group"
            )
            chinese = _translation_label(asset_name)
            label = _entry_label(asset_name, chinese)
            identifier = _safe_identifier("G", asset_name)
            add_entry(
                NodeSearchEntry(
                    identifier=identifier,
                    category=category,
                    english=asset_name,
                    chinese=chinese,
                    label=label,
                    description=f"Node group: {asset_name}",
                    kind="ASSET",
                    asset_name=asset_name,
                    asset_color_tag=color_tag,
                    menu_paths=(("Group \u25b8 " + asset_name,
                                 _official_translation("Group") + " \u25b8 " + asset_name,
                                 -1.0 if getattr(node_group, "is_linked_packed", False) else 0.0),),
                )
            )

    def add_asset_library_entries():
        space = context.space_data
        edit_tree = getattr(space, "edit_tree", None)
        if not edit_tree:
            return

        for blend_path, asset_item in _iter_asset_node_groups(file_available, edit_tree.bl_idname):
            asset_name = asset_item["name"]
            if _is_hidden_asset_name(asset_name):
                continue
            key = ("ASSET", str(blend_path), asset_name)
            if key in seen_keys:
                continue
            seen_keys.add(key)
            chinese = _translation_label(asset_name)
            label = _entry_label(asset_name, chinese)
            description = asset_item.get("description") or f"Node group asset: {asset_name}"
            category = asset_item.get("category") or "Asset"
            ensure_menus()
            paths = node_menu_search.asset_menu_paths(
                _asset_search_catalog(asset_item), asset_name, edit_tree.bl_idname,
                _official_translation, menu_details.get("asset_paths", {}))
            entry = NodeSearchEntry(
                identifier=_safe_identifier("A", asset_name, str(blend_path)),
                category=category,
                english=asset_name,
                chinese=chinese,
                label=label,
                description=description,
                kind="ASSET",
                asset_path=str(blend_path),
                asset_name=asset_name,
                asset_color_tag=asset_item.get("color_tag", ""),
                menu_paths=paths,
            )
            add_entry(entry)

    def add_zone_entries():
        space = context.space_data
        edit_tree = getattr(space, "edit_tree", None)
        if not edit_tree:
            return

        zones_by_tree = {
            "GeometryNodeTree": (
                ("Simulation", "GeometryNodeSimulationInput", "GeometryNodeSimulationOutput", "node.add_zone", "Simulation zone", True),
                ("Repeat", "GeometryNodeRepeatInput", "GeometryNodeRepeatOutput", "node.add_zone", "Repeat zone", True),
                ("For Each Element", "GeometryNodeForeachGeometryElementInput", "GeometryNodeForeachGeometryElementOutput", "node.add_zone", "For Each Element zone", False),
                ("Closure", "NodeClosureInput", "NodeClosureOutput", "node.add_zone", "Closure zone", False),
            ),
            "ShaderNodeTree": (
                ("Repeat", "GeometryNodeRepeatInput", "GeometryNodeRepeatOutput", "node.add_zone", "Repeat zone", False),
                ("Closure", "NodeClosureInput", "NodeClosureOutput", "node.add_zone", "Closure zone", False),
            ),
        }
        zones = zones_by_tree.get(edit_tree.bl_idname, ())
        for english, input_type, output_type, operator_id, description, add_default_geometry_link in zones:
            if not _node_type_exists_in_current_blender(input_type) or not _node_type_exists_in_current_blender(output_type):
                continue
            key = ("ZONE", input_type, output_type)
            if key in seen_keys:
                continue
            seen_keys.add(key)
            chinese = _translation_label(english)
            label = _entry_label(english, chinese)
            add_entry(
                NodeSearchEntry(
                    identifier=_safe_identifier("Z", english, input_type, output_type),
                    category="Simulation" if english != "Closure" else "Utilities > Closure",
                    english=english,
                    chinese=chinese,
                    label=label,
                    description=description,
                    kind="ZONE",
                    node_type=operator_id,
                    settings=(
                        ("input_node_type", input_type),
                        ("output_node_type", output_type),
                        ("add_default_geometry_link", add_default_geometry_link),
                    ),
                )
            )

    def add_builtin_entry(node_type: str, category: str = "Node", variant_label: str = "", settings=(), trusted_menu=False, variant_chinese: str = ""):
        key = (node_type, tuple(settings))
        if key in seen_keys:
            return
        if node_type not in capabilities:
            return

        seen_keys.add(key)

        bl_rna = bpy.types.Node.bl_rna_get_subclass(node_type)
        base_english = bl_rna.name if bl_rna and bl_rna.name else node_type
        if category == "Node":
            category = _fallback_category_for_node_type(node_type, base_english)
            if category == "Node":
                color_tag = capabilities[node_type]['color_tag']
                category = _asset_category_from_color_tag(color_tag) or category
        base_chinese = variant_chinese if variant_chinese and not variant_label else _translation_label(base_english, getattr(bl_rna, "translation_context", None))
        if node_type == "NodeFrame" and base_english == "Frame" and language == "zh_HANS":
            base_chinese = "框"
        if variant_label:
            english = f"{base_english} > {variant_label}"
            translated_variant = variant_chinese or _translation_label(variant_label)
            chinese = f"{base_chinese} > {translated_variant}"
        else:
            english = base_english
            chinese = base_chinese
        label = _entry_label(english, chinese)
        description = bl_rna.description if bl_rna and bl_rna.description else english
        add_entry(
            NodeSearchEntry(
                identifier=_safe_identifier("N", node_type, english, repr(settings)),
                category=category,
                english=english,
                chinese=chinese,
                label=label,
                description=description,
                kind="NODE",
                node_type=node_type,
                settings=tuple(settings),
                asset_color_tag=capabilities[node_type]['color_tag'],
            )
        )

    def add_compositor_manual_entries():
        tree = getattr(getattr(context, "space_data", None), "edit_tree", None)
        if not tree or tree.bl_idname != "CompositorNodeTree":
            return
        for node_type, category, english, chinese in COMPOSITOR_MANUAL_ENTRIES:
            if not bpy.types.Node.bl_rna_get_subclass(node_type) and not getattr(bpy.types, node_type, None):
                continue
            key = (node_type, ())
            if key in seen_keys:
                continue
            seen_keys.add(key)
            label = _entry_label(english, chinese)
            entry = NodeSearchEntry(
                identifier=_safe_identifier("N", node_type, english),
                category=category,
                english=english,
                chinese=chinese,
                label=label,
                description=english,
                kind="NODE",
                node_type=node_type,
            )
            add_entry(entry)

    cached_entries = _load_search_index_cache(context, cache_key)
    if cached_entries is not None and not capabilities.keys() <= {
        entry.node_type for entry in cached_entries if entry.kind == "NODE"
    }:
        # A partial/corrupt snapshot must not hide otherwise available nodes.
        cached_entries = None
        SEARCH_INDEX_MEMORY_KEYS.discard(cache_key)
    if cached_entries is not None:
        # This is the complete index for this build, registered node types and
        # asset snapshot. Live project groups are deliberately not persisted.
        for entry in cached_entries:
            add_entry(entry, prepared=True)
        add_local_groups()
        return

    cached_entries = _load_bundled_search_index(context)
    if cached_entries is not None:
        for entry in cached_entries:
            add_entry(entry)
            remember_key(entry)

    add_compositor_manual_entries()
    for node_type, category, variant_label, variant_chinese, settings in _iter_menu_entries(context):
        add_builtin_entry(node_type, category, variant_label, settings, trusted_menu=True, variant_chinese=variant_chinese)

    for cls in sorted(_iter_node_classes(), key=lambda item: item.bl_rna.name):
        add_builtin_entry(cls.bl_rna.identifier)

    ensure_menus()
    semantic_keys = {node_menu_search.semantic_key(e.node_type, e.settings)
                     for e in NODE_SEARCH_ENTRIES if e.kind == "NODE"}
    for key, (operator, settings, path) in menu_details.get("definitions", {}).items():
        if operator == "node.add_node" and key not in semantic_keys:
            english_parts = path[0].split(" " + native_search.ARROW + " ")
            chinese_parts = path[1].split(" " + native_search.ARROW + " ")
            category = " > ".join(english_parts[:-1])
            add_builtin_entry(key[0], category, settings=settings,
                              variant_chinese=chinese_parts[-1])
            semantic_keys.add(key)
        elif operator == "node.add_typed_bundle":
            english = path[0].split(" " + native_search.ARROW + " ")[-1]
            chinese = path[1].split(" " + native_search.ARROW + " ")[-1]
            add_entry(NodeSearchEntry(
                identifier=_safe_identifier("O", operator), category="Utilities > Bundle",
                english=english, chinese=chinese, label=_entry_label(english, chinese),
                description=bpy.ops.node.add_typed_bundle.get_rna_type().description,
                kind="ACTION", node_type=operator, asset_color_tag=capabilities.get("NodeCombineBundle", {}).get("color_tag", "NONE")))

    add_zone_entries()
    add_asset_library_entries()
    _save_search_index_cache(context, list(NODE_SEARCH_ENTRIES), cache_key)
    add_local_groups()


def _extension_match(entry: NodeSearchEntry, query: str, match=None) -> int:
    """Keep transliteration/aliases separate from official matching lengths."""
    english, chinese, aliases, compact_leaves, profiles = entry._extension_data
    if query == english or query == chinese:
        return 6
    compact = query.replace(" ", "")
    if match is not None:
        level = max(match["leaf_pinyin_level"], match["root_pinyin_level"])
    else:
        # Only transliteration is needed here, not the retired ranker's category,
        # whole-word, path and ordered-character tests for every candidate.
        level = 0
        if entry.leaf_pinyin_compact:
            level = _pinyin_match_level(compact, entry.leaf_pinyin_compact,
                                        entry.leaf_pinyin_boundaries, entry.leaf_pinyin_initials)
        if entry.root_pinyin_compact:
            level = max(level, _pinyin_match_level(compact, entry.root_pinyin_compact,
                                                   entry.root_pinyin_boundaries, entry.root_pinyin_initials))
        for value, boundaries, initials, _text in profiles:
            level = max(level, _pinyin_match_level(compact, value, boundaries, initials))
    for normalized in aliases:
        if query == normalized:
            return 6
        if normalized.startswith(query) and len(query) >= 2:
            level = max(level, 4)
    # Space-free input is a longstanding convenience, not native word matching.
    if len(compact) >= 4 and compact in compact_leaves:
        level = max(level, 5)
    if entry.language != "zh_HANS" and not query.isascii():
        level = max(level, search_language.extension_level(entry._language_profile, query, entry.language))
    return level


def _score_entry(entry: NodeSearchEntry, query: str, favorites: set[str], allow_weak_pinyin=False, match=None):
    if not query.strip():
        return None
    query, language = _query_language(query, entry.language)
    query_words, _groups = native_search.words(query)
    scores = [native_search.score(query_words, item) for item in entry._native_items(language)]
    scores = [score for score in scores if score is not None]
    if scores:
        return max(scores)
    level = _extension_match(entry, _normalize(query), match)
    return 900 + level if level >= (2 if allow_weak_pinyin else 3) else None


def _query_language(query, language=None):
    language = language or _search_language()
    if language == "zh_HANS":
        return query, 1 if re.search(r"[\u3400-\u9fff]", query) else 0
    query = node_registry.search_key(query, language)
    # Spanish shares Latin script with English: choose the stronger native
    # match below. Other scripts identify the intended index without mixing
    # translated path lengths into English ranking.
    return query, 2 if language == "es" else (0 if query.isascii() else 1)


def _search_candidates(language):
    global SEARCH_QUERY_ENTRIES, SEARCH_QUERY_ITEMS, SEARCH_PINYIN_INDEX
    if (len(SEARCH_QUERY_ENTRIES) != len(NODE_SEARCH_ENTRIES)
            or any(old is not new for old, new in zip(SEARCH_QUERY_ENTRIES, NODE_SEARCH_ENTRIES))):
        SEARCH_QUERY_ENTRIES = tuple(NODE_SEARCH_ENTRIES)
        SEARCH_QUERY_ITEMS = None
        SEARCH_PINYIN_INDEX = None
        SEARCH_QUERY_CACHE.clear()
    if SEARCH_QUERY_ITEMS is None:
        SEARCH_QUERY_ITEMS = {}
    if language not in SEARCH_QUERY_ITEMS:
        native, supplemental = [], []
        for entry in SEARCH_QUERY_ENTRIES:
            if not entry.native_hidden:
                target = native if entry.menu_paths or entry.kind == "ASSET" else supplemental
                target.extend(entry._native_items(language))
        for items in (native, supplemental):
            items.sort(key=lambda item: item.sort_key)
        SEARCH_QUERY_ITEMS[language] = (native, supplemental)
    return SEARCH_QUERY_ITEMS[language]


def _make_pinyin_index(entries):
    texts = []
    for entry in entries:
        if entry.native_hidden or entry.language != "zh_HANS":
            continue
        texts.extend(item.text for item in entry._native_items(1))
        texts.extend((entry.chinese, *entry.aliases))
    return pinyin_search.QueryIndex(texts, lambda text: (
        _pinyin_profile(text), *_alternate_pinyin_profiles(text)))


def _pinyin_queries(query):
    global SEARCH_PINYIN_INDEX
    if SEARCH_PINYIN_INDEX is None:
        SEARCH_PINYIN_INDEX = _make_pinyin_index(NODE_SEARCH_ENTRIES)
    return SEARCH_PINYIN_INDEX.resolve(query)


def _merge_pinyin_results(translations, original, strong_ids, extension_ids):
    resolved = []
    translated_ids = set()
    for query in translations:
        found = _search_entries(query, set())
        translated_strong = SEARCH_QUERY_CACHE[query][1]
        resolved.append((found, translated_strong))
        translated_ids.update(translated_strong)
    if len(resolved) == 1:
        preferred = resolved[0][0]
    else:
        # Homophones remain independent candidates. Interleave their strong
        # results before fuzzy tails instead of guessing one Chinese spelling.
        ranked = {}
        for group, (entries, relevant) in enumerate(resolved):
            for position, entry in enumerate(entries):
                key = (entry.identifier not in relevant, position, group)
                old = ranked.get(entry.identifier)
                if old is None or key < old[0]:
                    ranked[entry.identifier] = (key, entry)
        preferred = [entry for _key, entry in sorted(ranked.values(), key=lambda item: item[0])]
    seen = {entry.identifier for entry in preferred}
    extra = [entry for entry in original
             if entry.identifier not in seen and entry.identifier in extension_ids]
    strong_ids.clear()
    strong_ids.update(translated_ids)
    strong_ids.update(entry.identifier for entry in extra)
    return preferred + extra


def _english_query_has_priority(query, ranked, supplemental):
    if len(query.replace(" ", "")) < 4:
        return True
    words = native_search.words(query)[0]
    threshold = 1000 + 4 * len(words)
    candidates = [item for score, item in (*ranked, *supplemental) if score >= threshold]
    if len(words) <= 1:
        return bool(candidates)
    # Spelled-out syllables such as "shi li" must not be mistaken for a
    # scattered-letter match in "Utilities > ... > Shift". Real English
    # words and prefixes ("set pos", "noise tex") still take precedence.
    for item in candidates:
        available = list(item.words)
        for word in sorted(words, key=len, reverse=True):
            index = next((i for i, candidate in enumerate(available) if candidate.startswith(word)), None)
            if index is None:
                break
            available.pop(index)
        else:
            return True
    return False


def _search_entries(query: str, favorites: set[str]) -> list[NodeSearchEntry]:
    if not query.strip():
        return []
    query, language = _query_language(query)
    native_items, supplemental_items = _search_candidates(0 if language == 2 else language)
    cached = SEARCH_QUERY_CACHE.get(query)
    if cached is not None:
        ordered, strong_ids = cached
        if not favorites:
            return list(ordered)
        return sorted(ordered, key=lambda entry: not (
            entry.identifier in favorites and entry.identifier in strong_ids))
    extensions, weak_extensions = [], []
    normalized = _normalize(query)
    for entry in NODE_SEARCH_ENTRIES:
        if entry.native_hidden:
            continue
        level = _extension_match(entry, normalized)
        if level >= 3:
            extensions.append((level, entry))
        elif level == 2:
            weak_extensions.append((level, entry))

    ranked = native_search.ranked(native_items, query)
    supplemental = native_search.ranked(supplemental_items, query)
    secondary = []
    if language == 2:
        local_items, local_supplemental = _search_candidates(1)
        local = native_search.ranked(local_items, query)
        local_extra = native_search.ranked(local_supplemental, query)
        # Equal evidence favors the existing English order. A stronger Spanish
        # word match wins over an English fuzzy/initial match.
        english_score = ranked[0][0] if ranked else -1
        local_score = local[0][0] if local else -1
        if local_score > english_score:
            secondary, ranked, supplemental = ranked + supplemental, local, local_extra
            language = 1
        else:
            secondary = local + local_extra
            language = 0
    word_count = len(native_search.words(query)[0])
    strong_threshold = 1000 + 4 * word_count

    strong = [item.data for score, item in ranked if score >= strong_threshold]
    weak = [item.data for score, item in ranked if score < strong_threshold]
    extra_strong = [item.data for score, item in supplemental if score >= strong_threshold]
    extra_weak = [item.data for score, item in supplemental if score < strong_threshold]
    extension_key = lambda pair: (-pair[0], len(pair[1].english if language == 0 and pair[1].language != "zh_HANS" else pair[1].chinese), pair[1].english)
    extensions.sort(key=extension_key)
    ordered = strong + [entry for _level, entry in extensions] + weak + extra_strong + extra_weak
    ordered.extend(item.data for _score, item in secondary)
    if not ordered:
        weak_extensions.sort(key=extension_key)
        ordered = [entry for _level, entry in weak_extensions]
    seen = set()
    result = []
    for entry in ordered:
        if entry.identifier not in seen:
            seen.add(entry.identifier)
            result.append(entry)
    # Only relevant favorites are boosted; the underlying native order is stable.
    strong_ids = {entry.identifier for entry in strong + extra_strong}
    strong_ids.update(entry.identifier for _level, entry in extensions)
    strong_ids.update(item.data.identifier for score, item in secondary if score >= strong_threshold)
    # Keep English word/prefix/initial matches on the original ranking path.
    # Only complete, recognized pinyin gets the Chinese path's scores/weights.
    if (language == 0 and _search_language() == "zh_HANS"
            and pinyin_search.QUERY.fullmatch(normalized)
            and not _english_query_has_priority(normalized, ranked, supplemental)
            and not any(level >= 5 and normalized in entry._extension_data[2]
                        for level, entry in extensions)):
        translations = _pinyin_queries(normalized)
        if translations:
            result = _merge_pinyin_results(translations, result, strong_ids,
                                          {entry.identifier for _level, entry in extensions})
    # Cache only matching, not the live favorite boost or mutable result list.
    if len(SEARCH_QUERY_CACHE) >= 32:
        SEARCH_QUERY_CACHE.pop(next(iter(SEARCH_QUERY_CACHE)))
    SEARCH_QUERY_CACHE[query] = (tuple(result), frozenset(strong_ids))
    if favorites:
        result.sort(key=lambda entry: not (entry.identifier in favorites and entry.identifier in strong_ids))
    return result


def _store_cursor_location(context, event):
    space = context.space_data
    if not space or not getattr(space, "edit_tree", None):
        return

    if context.region and context.region.type == "WINDOW":
        area = context.area
        horizontal_pad = int(area.width / 10)
        vertical_pad = int(area.height / 10)
        x = min(max(horizontal_pad, event.mouse_region_x), area.width - horizontal_pad)
        y = min(max(vertical_pad, event.mouse_region_y), area.height - vertical_pad)
        space.cursor_location_from_region(x, y)
    else:
        space.cursor_location = space.edit_tree.view_center


def _add_builtin_node(context, entry: NodeSearchEntry):
    if not _node_type_exists_in_current_blender(entry.node_type):
        raise RuntimeError(f"Current Blender version does not support node type: {entry.node_type}")

    space = context.space_data
    edit_tree = space.edit_tree

    try:
        node = edit_tree.nodes.new(type=entry.node_type)
    except RuntimeError as ex:
        raise RuntimeError(str(ex)) from ex

    for selected_node in edit_tree.nodes:
        selected_node.select = False

    node.location = space.cursor_location
    node.select = True
    edit_tree.nodes.active = node
    _apply_node_settings(node, entry.settings)

    return node


def _apply_node_settings(node, settings: tuple[tuple[str, str], ...]):
    for name, value in settings:
        try:
            if name.startswith("inputs["):
                match = re.fullmatch(r"inputs\[(.+)\]\.default_value", name)
                if match:
                    socket_key = ast.literal_eval(match.group(1))
                    if isinstance(socket_key, (str, int)):
                        node.inputs[socket_key].default_value = value
                continue
            if name == "visible_output":
                if hasattr(node, "visible_output"):
                    setattr(node, name, value)
                continue
            setattr(node, name, value)
        except Exception:
            pass


def _load_asset_node_group(entry: NodeSearchEntry):
    if not entry.asset_path:
        return bpy.data.node_groups.get(entry.asset_name)
    if not Path(entry.asset_path).is_file():
        return None

    try:
        with bpy.data.libraries.load(entry.asset_path, link=False, assets_only=True) as (_data_from, data_to):
            data_to.node_groups = [entry.asset_name]
    except TypeError:
        with bpy.data.libraries.load(entry.asset_path, link=False) as (_data_from, data_to):
            data_to.node_groups = [entry.asset_name]

    # The appended datablock may be renamed by Blender. Never resolve an
    # external asset by display name: another library may contain that name.
    return next((group for group in data_to.node_groups if group), None)


def _add_asset_node(context, entry: NodeSearchEntry):
    node_group = _load_asset_node_group(entry)
    if not node_group:
        return None

    space = context.space_data
    edit_tree = space.edit_tree

    from nodeitems_builtins import node_tree_group_type

    node_type = node_tree_group_type.get(edit_tree.bl_idname, "GeometryNodeGroup")
    node = edit_tree.nodes.new(type=node_type)
    node.node_tree = node_group

    for selected_node in edit_tree.nodes:
        selected_node.select = False

    node.location = space.cursor_location
    node.select = True
    edit_tree.nodes.active = node

    return node


def _add_zone(context, entry: NodeSearchEntry):
    kwargs = {name: value for name, value in entry.settings}
    try:
        result = bpy.ops.node.add_zone("EXEC_DEFAULT", **kwargs)
    except Exception:
        return None
    if "FINISHED" not in result:
        return None
    return getattr(context.space_data.edit_tree.nodes, "active", None)


def _add_menu_action(context, entry: NodeSearchEntry):
    if entry.node_type != "node.add_typed_bundle":
        return None
    result = bpy.ops.node.add_typed_bundle("EXEC_DEFAULT", use_transform=False)
    return context.space_data.edit_tree.nodes.active if "FINISHED" in result else None


def _uniform_shader():
    global GPU_UNIFORM_SHADER
    if GPU_UNIFORM_SHADER is None:
        GPU_UNIFORM_SHADER = gpu.shader.from_builtin("UNIFORM_COLOR")
    return GPU_UNIFORM_SHADER


def _warm_search_font():
    # BLF lazily loads its CJK fallback on the first width measurement. Prepare
    # that face before typing, without drawing or changing the user's fonts.
    if bpy.app.background:
        return None
    if ACTIVE_CONSOLE_OPERATOR is not None:
        return 1.0
    try:
        blf.size(FONT_ID, _scaled(13, _ui_scale()))
        samples = {"zh_HANS": "中文", "ja_JP": "日本語ノード", "ko_KR": "노드",
                   "ru_RU": "Узел", "es": "Español", "en_US": "Node"}
        blf.dimensions(FONT_ID, samples.get(_search_language(), "Node"))
    except (RuntimeError, ValueError):
        pass
    return None


def _draw_rect(x: float, y: float, width: float, height: float, color: tuple[float, float, float, float]):
    shader = _uniform_shader()
    vertices = ((x, y), (x + width, y), (x + width, y + height), (x, y + height))
    batch = batch_for_shader(shader, "TRI_FAN", {"pos": vertices})
    shader.bind()
    shader.uniform_float("color", color)
    batch.draw(shader)


def _draw_horizontal_fade(x: float, y: float, width: float, height: float, color: tuple[float, float, float, float], steps: int = 10):
    if width <= 0 or height <= 0:
        return

    previous_blend = None
    try:
        previous_blend = gpu.state.blend_get()
        gpu.state.blend_set("ALPHA")
    except Exception:
        previous_blend = None

    try:
        step_width = width / steps
        for step in range(steps):
            alpha = color[3] * ((step + 1) / steps)
            _draw_rect(x + step * step_width, y, step_width + 1, height, (color[0], color[1], color[2], alpha))
    finally:
        try:
            gpu.state.blend_set(previous_blend if previous_blend is not None else "NONE")
        except Exception:
            pass


def _draw_right_rounded_fill(x: float, y: float, width: float, height: float, radius: float, color: tuple[float, float, float, float]):
    if width <= 0 or height <= 0:
        return

    radius = max(0, min(radius, width / 2, height / 2))
    if width > radius:
        _draw_rect(x, y, width - radius, height, color)
    cap_width = min(width, radius * 2)
    _draw_rounded_rect(x + width - cap_width, y, cap_width, height, radius, color)


def _rounded_rect_vertices(x: float, y: float, width: float, height: float, radius: float, segments: int = 8):
    radius = max(0, min(radius, width / 2, height / 2))
    corners = (
        (x + width - radius, y + height - radius, 0, math.pi / 2),
        (x + radius, y + height - radius, math.pi / 2, math.pi),
        (x + radius, y + radius, math.pi, math.pi * 1.5),
        (x + width - radius, y + radius, math.pi * 1.5, math.pi * 2),
    )
    vertices = [(x + width / 2, y + height / 2)]

    for cx, cy, start, end in corners:
        for step in range(segments + 1):
            angle = start + (end - start) * (step / segments)
            vertices.append((cx + math.cos(angle) * radius, cy + math.sin(angle) * radius))

    vertices.append(vertices[1])
    return vertices


def _draw_rounded_rect(
    x: float,
    y: float,
    width: float,
    height: float,
    radius: float,
    color: tuple[float, float, float, float],
):
    shader = _uniform_shader()
    batch = batch_for_shader(shader, "TRI_FAN", {"pos": _rounded_rect_vertices(x, y, width, height, radius)})
    previous_blend = None
    if color[3] < 1.0:
        try:
            previous_blend = gpu.state.blend_get()
            gpu.state.blend_set("ALPHA")
        except Exception:
            previous_blend = None
    shader.bind()
    shader.uniform_float("color", color)
    batch.draw(shader)
    if color[3] < 1.0 and previous_blend is not None:
        try:
            gpu.state.blend_set(previous_blend)
        except Exception:
            pass


def _draw_rounded_panel(
    x: float,
    y: float,
    width: float,
    height: float,
    radius: float,
    fill: tuple[float, float, float, float],
    border: tuple[float, float, float, float] = BORDER_COLOR,
):
    _draw_rounded_rect(x, y, width, height, radius, border)
    _draw_rounded_rect(x + 1, y + 1, width - 2, height - 2, max(0, radius - 1), fill)


def _draw_text(text: str, x: float, y: float, size: int, color: tuple[float, float, float, float]):
    blf.size(FONT_ID, size)
    blf.color(FONT_ID, *color)
    blf.position(FONT_ID, x, y, 0)
    blf.draw(FONT_ID, text)


def _draw_drag_grip(x, center_y, scale, active=False):
    color = (0.68, 0.68, 0.70, 0.80) if active else (0.48, 0.48, 0.50, 0.38)
    thickness = max(1, _scaled(1, scale))
    for offset in (-3, 0, 3):
        _draw_rounded_rect(x, center_y + _scaled(offset, scale) - thickness / 2,
                           _scaled(10, scale), thickness, thickness / 2, color)


def _draw_label_text(label: str, x: float, y: float, max_width: float, size: int, secondary_color: tuple[float, float, float, float] = SECONDARY_TEXT_COLOR):
    if " / " not in label:
        _draw_text(_clip_text(label, max_width, size), x, y, size, TEXT_COLOR)
        return

    primary, secondary = label.split(" / ", 1)
    separator = " / "
    primary_width = _text_width(primary, size)
    separator_width = _text_width(separator, size)
    if primary_width + separator_width >= max_width:
        _draw_text(_clip_text(primary, max_width, size), x, y, size, TEXT_COLOR)
        return

    _draw_text(primary, x, y, size, TEXT_COLOR)
    secondary_x = x + primary_width
    secondary_text = _clip_text(separator + secondary, max_width - primary_width, size)
    _draw_text(secondary_text, secondary_x, y, size, secondary_color)


def _draw_input_icon(x, y, height, scale):
    icon_y = y + (height - _scaled(13, scale)) / 2
    _draw_text("⌕", x + _scaled(10, scale), icon_y, _scaled(20, scale), MUTED_TEXT_COLOR)
    return x + _scaled(32, scale)


def _input_text_metrics(display_query: str, y: float, height: float, scale: float):
    size = _scaled(13, scale)
    baseline = y + (height - size) / 2 + _scaled(1, scale)
    # Both composers share the same platform-specific CJK and Latin calibration.
    if display_query:
        baseline += 2 * _scaled(1, scale)
        if re.search(r"[\u3400-\u9fff\uf900-\ufaff\U00020000-\U000323af]", display_query):
            baseline -= _scaled(2, scale)
            if sys.platform == "win32":
                baseline += 2 * _scaled(1, scale)
        elif sys.platform == "darwin" and display_query.isascii():
            baseline -= 2 * _scaled(1, scale)
    return size, baseline


def _draw_centered_text(text: str, x: float, y: float, width: float, height: float, size: int, color: tuple[float, float, float, float]):
    blf.size(FONT_ID, size)
    text_width, text_height = blf.dimensions(FONT_ID, text)
    _draw_text(text, x + (width - text_width) / 2, y + (height - text_height) / 2, size, color)


def _draw_text_vcenter(text: str, x: float, y: float, height: float, size: int, color: tuple[float, float, float, float]):
    blf.size(FONT_ID, size)
    _text_width_value, text_height = blf.dimensions(FONT_ID, text)
    _draw_text(text, x, y + (height - text_height) / 2, size, color)


def _text_width(text: str, size: int) -> float:
    cache_key = (text, int(size))
    cached = TEXT_WIDTH_CACHE.get(cache_key)
    if cached is not None:
        return cached
    blf.size(FONT_ID, size)
    width = blf.dimensions(FONT_ID, text)[0]
    if len(TEXT_WIDTH_CACHE) > 4096:
        TEXT_WIDTH_CACHE.clear()
    TEXT_WIDTH_CACHE[cache_key] = width
    return width


def _abbreviate_label(label: str, max_chars: int = 12) -> str:
    label = label.split(" / ")[0].split(" > ")[0].strip()
    if len(label) <= max_chars:
        return label

    words = label.split()
    if len(words) >= 2:
        first = words[0][:4]
        last = words[-1][: max(3, max_chars - len(first) - 2)]
        return f"{first}. {last}"

    return f"{label[: max_chars - 1]}."


def _fit_text(text: str, max_width: float, size: int) -> str:
    if _text_width(text, size) <= max_width:
        return text
    ellipsis = "."
    trimmed = text
    while trimmed and _text_width(trimmed + ellipsis, size) > max_width:
        trimmed = trimmed[:-1]
    return (trimmed + ellipsis) if trimmed else ellipsis


def _clip_text(text: str, max_width: float, size: int) -> str:
    if max_width <= 0:
        return ""
    if _text_width(text, size) <= max_width:
        return text
    clipped = text
    while clipped and _text_width(clipped, size) > max_width:
        clipped = clipped[:-1]
    return clipped


class ENS_AddNodeByEnglishSearch(Operator):
    bl_idname = "node.node_console"
    bl_label = "Node Console"
    bl_description = "Search and add nodes"
    bl_options = {"REGISTER", "UNDO"}

    _draw_handler = None
    _assistant = None
    _query = ""
    _selected_index = 0
    _results: list[NodeSearchEntry] = []
    _favorites: set[str] = set()
    _favorite_meta: dict[str, str] = {}
    _panel_rect = (0, 0, 0, 0)
    _rows_top = 0
    _row_height = ROW_HEIGHT
    _padding = PANEL_PADDING
    _search_height = SEARCH_HEIGHT
    _clear_button_rect = (0, 0, 0, 0)
    _search_field_rect = (0, 0, 0, 0)
    _resize_handle_rect = (0, 0, 0, 0)
    _resizing_width = False
    _resize_handle_hover = False
    _resize_start_mouse_x = 0
    _resize_start_width = PANEL_WIDTH
    _resize_live_width = None
    _context_menu_index = None
    _context_menu_kind = None
    _context_menu_shortcut = None
    _context_menu_rect = (0, 0, 0, 0)
    _context_menu_hover = None
    _anchor_x = 0
    _anchor_y = 0
    _panel_x = None
    _search_y = None
    _placing_node = None
    _scroll_offset = 0
    _scroll_remainder = 0.0
    _visible_limit = MAX_RESULTS
    _shortcuts: list[str] = []
    _shortcut_press_identifier = None
    _shortcut_press_mouse = (0, 0)
    _shortcut_drag_mouse = (0, 0)
    _shortcut_dragging = False
    _shortcut_press_time = 0.0
    _shortcut_grab_offset = 0.0
    _shortcut_row_offsets = None
    _shortcut_animation_timer = None
    _shortcut_animation_time = 0.0
    _shortcut_next_scroll_time = 0.0
    _tree_id = ""
    _hovered_result_index = None
    _keyboard_selection_active = False
    _pending_native_transform = False
    _placement_uses_native_transform = True
    _timer = None
    _owner_window = None
    _owner_area = None
    _owner_region = None
    _owner_space = None
    _owner_tree = None
    _snippet_mode = False

    @classmethod
    def poll(cls, context):
        space = context.space_data
        if not space or space.type != "NODE_EDITOR":
            return False
        return bool(getattr(space, "edit_tree", None) or getattr(space, "node_tree", None))

    def _refresh_results(self):
        query = self._search_query()
        if self._snippet_mode:
            self._results = _search_snippets(query, self._tree_id, self._favorites)
        elif self._showing_shortcuts():
            self._results = [NODE_ENTRY_BY_ID[item] for item in self._shortcuts if item in NODE_ENTRY_BY_ID]
        else:
            self._results = _search_entries(query, self._favorites)
        self._close_context_menu()
        self._scroll_offset = min(self._scroll_offset, max(0, len(self._results) - 1))
        if not self._results:
            self._selected_index = 0
            return
        self._selected_index = max(0, min(self._selected_index, len(self._results) - 1))

    def _refresh_query_results(self):
        if self._assistant and self._assistant.enabled:
            return
        self._shortcut_row_offsets = {}
        self._selected_index = 0
        self._scroll_offset = 0
        self._hovered_result_index = None
        self._keyboard_selection_active = False
        self._refresh_results()
        self._keyboard_selection_active = bool(_normalize(self._search_query()) and self._results)

    def _search_query(self):
        # Composition is drawn in the field but is not a search until committed.
        return self._query

    def _showing_shortcuts(self):
        return not self._snippet_mode and not _normalize(self._search_query())

    def _move_result_selection(self, direction):
        if not self._results:
            return
        if self._keyboard_selection_active or self._hovered_result_index is not None:
            self._selected_index = max(0, min(len(self._results) - 1, self._selected_index + direction))
        else:
            self._selected_index = 0
        self._hovered_result_index = None
        self._keyboard_selection_active = True
        self._scroll_offset = min(self._scroll_offset, self._selected_index)
        if self._selected_index >= self._scroll_offset + self._visible_limit:
            self._scroll_offset = self._selected_index - self._visible_limit + 1

    def _stop_shortcut_animation(self, context):
        if self._shortcut_animation_timer is not None:
            context.window_manager.event_timer_remove(self._shortcut_animation_timer)
            self._shortcut_animation_timer = None

    def _start_shortcut_animation(self, context):
        self._shortcut_animation_time = time.monotonic()
        if self._shortcut_animation_timer is None:
            self._shortcut_animation_timer = context.window_manager.event_timer_add(1 / 60, window=context.window)

    def _step_shortcut_animation(self, context):
        now = time.monotonic()
        decay = math.exp(-max(0.0, now - self._shortcut_animation_time) / 0.055)
        self._shortcut_animation_time = now
        self._shortcut_row_offsets = {
            identifier: offset * decay
            for identifier, offset in (self._shortcut_row_offsets or {}).items()
            if abs(offset * decay) > 0.25
        }
        if self._shortcut_press_identifier is None and not self._shortcut_row_offsets:
            self._stop_shortcut_animation(context)

    def _reset_shortcut_drag(self, context=None, settle=False):
        self._shortcut_press_identifier = None
        self._shortcut_dragging = False
        self._shortcut_next_scroll_time = 0.0
        if not settle:
            self._shortcut_row_offsets = {}
            if context is not None:
                self._stop_shortcut_animation(context)

    def _shortcut_floating_y(self):
        bottom = self._rows_top - min(self._visible_limit, len(self._results)) * self._row_height
        return max(bottom, min(self._rows_top - self._row_height,
                               self._shortcut_drag_mouse[1] - self._shortcut_grab_offset))

    def _shortcut_drop_index(self, mouse):
        x, y, width, _height = self._panel_rect
        mouse_x, mouse_y = mouse
        if not (x + self._padding <= mouse_x <= x + width - self._padding):
            return None
        if not (y + self._padding <= mouse_y <= self._rows_top) or not self._results:
            return None
        index = self._scroll_offset + int((self._rows_top - mouse_y) // self._row_height)
        return min(index, self._scroll_offset + self._visible_limit - 1, len(self._results) - 1)

    def _update_shortcut_drag(self):
        index = self._shortcut_drop_index(self._shortcut_drag_mouse)
        source = next((i for i, entry in enumerate(self._results)
                       if entry.identifier == self._shortcut_press_identifier), None)
        if index is None or source is None or index == source:
            return
        old_indices = {entry.identifier: i for i, entry in enumerate(self._results)}
        self._results.insert(index, self._results.pop(source))
        offsets = self._shortcut_row_offsets or {}
        # Keep each neighbor at its previous screen position, then ease into its new slot.
        self._shortcut_row_offsets = {
            entry.identifier: offsets.get(entry.identifier, 0.0) + (i - old_indices[entry.identifier]) * self._row_height
            for i, entry in enumerate(self._results)
            if entry.identifier != self._shortcut_press_identifier
        }
        self._selected_index = index
        self._hovered_result_index = index

    def _shortcut_drag_timer(self):
        if not self._shortcut_dragging or self._shortcut_drop_index(self._shortcut_drag_mouse) is None:
            return
        # RNA Event has no timer identity. Throttle scrolling by elapsed time,
        # independent of animation ticks and timers belonging to other add-ons.
        now = time.monotonic()
        if now < self._shortcut_next_scroll_time:
            return
        mouse_y = self._shortcut_drag_mouse[1]
        bottom = self._rows_top - min(self._visible_limit, len(self._results)) * self._row_height
        if mouse_y > self._rows_top - self._row_height / 2:
            self._scroll_results(-1)
        elif mouse_y < bottom + self._row_height / 2:
            self._scroll_results(1)
        else:
            return
        self._shortcut_next_scroll_time = now + 0.2
        self._update_shortcut_drag()

    def _handle_shortcut_drag(self, context, event):
        if event.type == "WINDOW_DEACTIVATE" or (event.type in {"ESC", "RIGHTMOUSE"} and event.value == "PRESS"):
            self._reset_shortcut_drag(context)
            self._refresh_results()
        elif event.type == "MOUSEMOVE":
            self._shortcut_drag_mouse = (event.mouse_region_x, event.mouse_region_y)
            dx = event.mouse_region_x - self._shortcut_press_mouse[0]
            dy = event.mouse_region_y - self._shortcut_press_mouse[1]
            if dx * dx + dy * dy >= _scaled(5, _ui_scale()) ** 2:
                self._shortcut_dragging = True
            if self._shortcut_dragging:
                self._update_shortcut_drag()
        elif event.type in {"WHEELUPMOUSE", "WHEELDOWNMOUSE", "TRACKPADPAN", "MOUSEPAN"}:
            if self._shortcut_dragging:
                self._scroll_results(self._scroll_amount_from_event(event))
                self._update_shortcut_drag()
        elif event.type == "LEFTMOUSE" and event.value == "RELEASE":
            self._shortcut_drag_mouse = (event.mouse_region_x, event.mouse_region_y)
            drop_index = self._shortcut_drop_index(self._shortcut_drag_mouse)
            identifier = self._shortcut_press_identifier
            was_dragging = self._shortcut_dragging
            if was_dragging and drop_index is not None:
                self._update_shortcut_drag()
                try:
                    _save_shortcut_order_for_tree(self._tree_id, [entry.identifier for entry in self._results])
                except (OSError, ValueError) as exc:
                    self._reset_shortcut_drag(context)
                    self._refresh_results()
                    self.report({"WARNING"}, str(exc))
                    self._tag_owner_redraw(context)
                    return {"RUNNING_MODAL"}
                self._shortcuts = _load_shortcuts_for_tree(self._tree_id)
                target_y = self._rows_top - (drop_index - self._scroll_offset + 1) * self._row_height
                self._shortcut_row_offsets[identifier] = self._shortcut_floating_y() - target_y
            self._reset_shortcut_drag(context, settle=was_dragging and drop_index is not None)
            if not was_dragging and drop_index is not None and self._results[drop_index].identifier == identifier:
                self._selected_index = drop_index
                return self._confirm(context, event)
            self._refresh_results()
        self._tag_owner_redraw(context)
        return {"RUNNING_MODAL"}

    def _close_context_menu(self):
        self._context_menu_index = None
        self._context_menu_kind = None
        self._context_menu_shortcut = None
        self._context_menu_hover = None

    def _capture_context_owner(self, context):
        self._owner_window = context.window.as_pointer() if context.window else None
        self._owner_area = context.area.as_pointer() if context.area else None
        self._owner_region = context.region.as_pointer() if context.region else None
        self._owner_space = context.space_data.as_pointer() if context.space_data else None
        tree = getattr(context.space_data, "edit_tree", None) or getattr(context.space_data, "node_tree", None)
        self._owner_tree = tree.as_pointer() if tree else None

    def _owns_context(self, context) -> bool:
        if self._owner_window and (not context.window or context.window.as_pointer() != self._owner_window):
            return False
        if self._owner_area and (not context.area or context.area.as_pointer() != self._owner_area):
            return False
        if self._owner_region and (not context.region or context.region.as_pointer() != self._owner_region):
            return False
        if self._owner_space and (not context.space_data or context.space_data.as_pointer() != self._owner_space):
            return False
        tree = getattr(context.space_data, "edit_tree", None) or getattr(context.space_data, "node_tree", None) if context.space_data else None
        if self._owner_tree and (not tree or tree.as_pointer() != self._owner_tree):
            assistant = self._assistant
            return bool(assistant and assistant.preview and assistant.native.tree == tree
                        and assistant.native.source.as_pointer() == self._owner_tree)
        return True

    def _tag_owner_redraw(self, context):
        if context.area and (not self._owner_area or context.area.as_pointer() == self._owner_area):
            context.area.tag_redraw()

    def _finish(self, context, result):
        global ACTIVE_CONSOLE_OPERATOR
        if self._assistant:
            self._assistant.stop(context)
            self._assistant = None
        if self._draw_handler is not None:
            SpaceNodeEditor.draw_handler_remove(self._draw_handler, "WINDOW")
            self._draw_handler = None
        if self._timer is not None:
            try:
                context.window_manager.event_timer_remove(self._timer)
            except Exception:
                pass
            self._timer = None
        self._placing_node = None
        self._reset_shortcut_drag(context)
        self._pending_native_transform = False
        self._placement_uses_native_transform = True
        if ACTIVE_CONSOLE_OPERATOR is self:
            ACTIVE_CONSOLE_OPERATOR = None
        self._tag_owner_redraw(context)
        return result

    def _hide_console(self, context):
        if self._draw_handler is not None:
            SpaceNodeEditor.draw_handler_remove(self._draw_handler, "WINDOW")
            self._draw_handler = None
        self._tag_owner_redraw(context)

    def _move_placing_node(self, context, event):
        if not self._placing_node:
            return
        space = context.space_data
        if event and context.region and context.region.type == "WINDOW":
            space.cursor_location_from_region(event.mouse_region_x, event.mouse_region_y)
        self._placing_node.location = space.cursor_location

    def _start_native_node_transform(self, context) -> bool:
        try:
            result = bpy.ops.node.translate_attach_remove_on_cancel("INVOKE_DEFAULT")
            return "RUNNING_MODAL" in result or "FINISHED" in result
        except Exception:
            return False

    def _begin_placement(self, context, event, node, *, use_native_transform: bool = True):
        self._placing_node = node
        self._placement_uses_native_transform = use_native_transform
        self._move_placing_node(context, event)
        self._hide_console(context)
        if context.area:
            context.area.tag_redraw()

        if event and event.type == "LEFTMOUSE" and event.value == "PRESS" and use_native_transform:
            self._pending_native_transform = True
            return {"RUNNING_MODAL"}

        if use_native_transform and self._start_native_node_transform(context):
            return self._finish(context, {"FINISHED"})

        return {"RUNNING_MODAL"}

    def _cancel_placement(self, context):
        node = self._placing_node
        self._placing_node = None
        self._placement_uses_native_transform = True
        if node:
            try:
                node.id_data.nodes.remove(node)
            except Exception:
                pass
        return self._finish(context, {"CANCELLED"})

    def _confirm(self, context, event):
        if not self._results:
            return self._finish(context, {"CANCELLED"})

        entry = self._results[self._selected_index]
        if entry.kind == "NODE":
            try:
                node = _add_builtin_node(context, entry)
                return self._begin_placement(context, event, node)
            except RuntimeError as ex:
                self.report({"ERROR"}, str(ex))
                return self._finish(context, {"CANCELLED"})

        if entry.kind == "ASSET":
            result = _add_asset_node(context, entry)
            if result:
                return self._begin_placement(context, event, result)

            self.report({"ERROR"}, f"Unable to add asset node: {entry.asset_name}")
            return self._finish(context, {"CANCELLED"})

        if entry.kind == "ZONE":
            result = _add_zone(context, entry)
            if result:
                return self._begin_placement(context, event, result)

            self.report({"ERROR"}, f"Unable to add zone: {entry.english}")
            return self._finish(context, {"CANCELLED"})

        if entry.kind == "ACTION":
            try:
                result = _add_menu_action(context, entry)
                if result:
                    return self._begin_placement(context, event, result)
            except RuntimeError as ex:
                self.report({"ERROR"}, str(ex))
            return self._finish(context, {"CANCELLED"})

        if entry.kind == "SNIPPET":
            _store_cursor_location(context, event)
            result = _insert_snippet(context, entry)
            if result:
                return self._begin_placement(context, event, result, use_native_transform=False)
            self.report({"ERROR"}, f"Unable to add snippet: {entry.label}")
            return self._finish(context, {"CANCELLED"})

        return self._finish(context, {"CANCELLED"})

    def _row_index_from_mouse(self, event):
        x, y, width, height = self._panel_rect
        mouse_x = event.mouse_region_x
        mouse_y = event.mouse_region_y
        rows_top = self._rows_top

        if mouse_x < x or mouse_x > x + width:
            return None
        if mouse_y > rows_top or mouse_y < y + self._padding:
            return None

        index = self._scroll_offset + int((rows_top - mouse_y) // self._row_height)
        if self._scroll_offset <= index < min(len(self._results), self._scroll_offset + self._visible_limit):
            return index
        return None

    def _mouse_in_panel(self, event):
        x, y, width, height = self._panel_rect
        return x <= event.mouse_region_x <= x + width and y <= event.mouse_region_y <= y + height

    def _clear_button_from_mouse(self, event) -> bool:
        if not self._query:
            return False
        x, y, width, height = self._clear_button_rect
        return x <= event.mouse_region_x <= x + width and y <= event.mouse_region_y <= y + height

    def _resize_handle_from_mouse(self, event) -> bool:
        x, y, width, height = self._resize_handle_rect
        return width > 0 and x <= event.mouse_region_x <= x + width and y <= event.mouse_region_y <= y + height

    def _console_width_for_draw(self) -> float:
        if self._resizing_width and isinstance(self._resize_live_width, (int, float)):
            return max(PANEL_MIN_WIDTH, min(PANEL_MAX_WIDTH, float(self._resize_live_width)))
        return _console_width()

    def _set_console_width_from_mouse(self, context, event, *, save: bool):
        scale = _ui_scale()
        if scale <= 0:
            return
        delta = (event.mouse_region_x - self._resize_start_mouse_x) / scale
        value = max(PANEL_MIN_WIDTH, min(PANEL_MAX_WIDTH, self._resize_start_width + delta))
        self._resize_live_width = value
        if not save:
            if context.area:
                context.area.tag_redraw()
            return
        prefs = _preferences()
        if prefs:
            prefs.console_width = value
        else:
            _update_settings({"console_width": value})
        if context.area:
            context.area.tag_redraw()

    def _clear_query(self):
        self._query = ""
        self._scroll_remainder = 0.0
        self._refresh_query_results()

    def _context_menu_items(self):
        if self._context_menu_kind == "RESIZE":
            return (("RESET_WIDTH", _ui_text("Reset Width")),)
        if self._context_menu_kind == "SHORTCUT":
            return (("REMOVE_SHORTCUT", _ui_text("Remove Shortcut")),)
        if (
            self._context_menu_kind == "RESULT"
            and self._context_menu_index is not None
            and self._context_menu_index < len(self._results)
            and self._results[self._context_menu_index].kind == "SNIPPET"
        ):
            return (("FAVORITE", _ui_text("Add Favorite")), ("UNFAVORITE", _ui_text("Remove Favorite")), ("REMOVE_SNIPPET", _ui_text("Remove Snippet Node")))
        return (("FAVORITE", _ui_text("Add Favorite")), ("UNFAVORITE", _ui_text("Remove Favorite")), ("SHORTCUT", _ui_text("Add Shortcut")))

    def _context_menu_action_from_mouse(self, event):
        x, y, width, height = self._context_menu_rect
        mouse_x = event.mouse_region_x
        mouse_y = event.mouse_region_y
        if mouse_x < x or mouse_x > x + width or mouse_y < y or mouse_y > y + height:
            return None

        items = self._context_menu_items()
        row = int((y + height - mouse_y) // (height / len(items)))
        return items[max(0, min(len(items) - 1, row))][0]

    def _update_context_menu_hover(self, event):
        self._context_menu_hover = self._context_menu_action_from_mouse(event)

    def _set_favorite(self, index, should_favorite: bool):
        if index is None or index >= len(self._results):
            return

        entry = self._results[index]
        identifier = entry.identifier
        all_favorites = _load_favorites()
        if should_favorite:
            all_favorites.add(identifier)
            self._favorites.add(identifier)
            self._favorite_meta[identifier] = entry.label
            favorite_tree_meta = _load_identifier_tree_meta("favorite_tree_meta")
            if self._tree_id:
                favorite_tree_meta.setdefault(identifier, set()).add(self._tree_id)
            _save_favorites(all_favorites, self._favorite_meta, favorite_tree_meta)
        else:
            _remove_favorite(identifier, self._tree_id)
            self._favorites = _load_favorites_for_tree(self._tree_id)
            self._favorite_meta = _load_favorite_meta()
        self._refresh_results()

    def _remove_snippet_result(self, index):
        if index is None or index >= len(self._results):
            return
        entry = self._results[index]
        if entry.kind != "SNIPPET":
            return
        snippet_id = entry.identifier.split(":", 1)[1] if ":" in entry.identifier else ""
        if not snippet_id:
            return
        try:
            _save_snippets([snippet for snippet in _load_snippets() if snippet.get("id") != snippet_id])
        except (OSError, ValueError, TypeError) as exc:
            self.report({"ERROR"}, f"{_ui_text('Could not save snippet library')}: {exc}")
            return
        _remove_favorite(entry.identifier, self._tree_id)
        self._favorites = _load_favorites_for_tree(self._tree_id)
        self._favorite_meta = _load_favorite_meta()
        self._selected_index = 0
        self._scroll_offset = 0
        self._refresh_results()

    def _open_context_menu(self, event, index, context=None):
        if index is None:
            return

        self._context_menu_index = index
        self._context_menu_kind = "RESULT"
        self._context_menu_shortcut = None
        scale = _ui_scale()
        width = _scaled(CONTEXT_MENU_WIDTH, scale)
        row_height = _scaled(CONTEXT_MENU_ROW_HEIGHT, scale)
        x = event.mouse_region_x
        menu_height = row_height * len(self._context_menu_items())
        y = event.mouse_region_y - menu_height
        region = getattr(context, "region", None)
        if region is not None:
            x = max(0, min(x, region.width - width))
            y = max(0, min(y, region.height - menu_height))
        self._context_menu_rect = (x, y, width, menu_height)
        self._context_menu_hover = None

    def _open_shortcut_context_menu(self, event, identifier: str):
        self._context_menu_index = None
        self._context_menu_kind = "SHORTCUT"
        self._context_menu_shortcut = identifier
        scale = _ui_scale()
        label_size = _scaled(13, scale)
        label_width = _text_width(_ui_text("Remove Shortcut"), label_size)
        width = max(_scaled(82, scale), label_width + _scaled(24, scale))
        row_height = _scaled(CONTEXT_MENU_ROW_HEIGHT, scale)
        menu_height = row_height * len(self._context_menu_items())
        x = event.mouse_region_x
        y = event.mouse_region_y - menu_height
        if self._panel_rect[2]:
            panel_x, panel_y, panel_width, panel_height = self._panel_rect
            x = min(max(panel_x, x), panel_x + panel_width - width)
            y = max(1, y)
        self._context_menu_rect = (x, y, width, menu_height)
        self._context_menu_hover = self._context_menu_action_from_mouse(event)

    def _open_resize_context_menu(self, event):
        self._context_menu_index = None
        self._context_menu_kind = "RESIZE"
        self._context_menu_shortcut = None
        scale = _ui_scale()
        label_size = _scaled(13, scale)
        label_width = _text_width(_ui_text("Reset Width"), label_size)
        width = max(_scaled(82, scale), label_width + _scaled(24, scale))
        row_height = _scaled(CONTEXT_MENU_ROW_HEIGHT, scale)
        menu_height = row_height * len(self._context_menu_items())
        panel_x, _panel_y, panel_width, _panel_height = self._panel_rect
        _field_x, field_y, _field_width, field_height = self._search_field_rect
        x = panel_x + panel_width + _scaled(4, scale)
        y = field_y + (field_height - menu_height) / 2
        self._context_menu_rect = (x, y, width, menu_height)
        self._context_menu_hover = self._context_menu_action_from_mouse(event)

    def _scroll_results(self, amount: int) -> bool:
        if not self._results or self._visible_limit <= 0:
            return False

        max_scroll = max(0, len(self._results) - self._visible_limit)
        old_offset = self._scroll_offset
        self._scroll_offset = min(max(0, self._scroll_offset + amount), max_scroll)
        if self._selected_index < self._scroll_offset:
            self._selected_index = self._scroll_offset
        elif self._selected_index >= self._scroll_offset + self._visible_limit:
            self._selected_index = self._scroll_offset + self._visible_limit - 1
        self._selected_index = max(0, min(self._selected_index, len(self._results) - 1))
        return self._scroll_offset != old_offset

    def _scroll_amount_from_event(self, event) -> int:
        if event.type in {"WHEELDOWNMOUSE", "WHEELOUTMOUSE"}:
            self._scroll_remainder = 0.0
            return 1
        if event.type in {"WHEELUPMOUSE", "WHEELINMOUSE"}:
            self._scroll_remainder = 0.0
            return -1
        if event.type in {"TRACKPADPAN", "MOUSEPAN"}:
            delta_y = getattr(event, "mouse_prev_y", event.mouse_region_y) - getattr(event, "mouse_y", event.mouse_region_y)
            if delta_y == 0:
                delta_y = getattr(event, "mouse_prev_y", event.mouse_region_y) - event.mouse_region_y
            if delta_y == 0:
                return 0

            row_step = max(16.0, self._row_height * 0.9)
            self._scroll_remainder += -delta_y / row_step
            amount = int(self._scroll_remainder)
            if amount == 0:
                return 0

            amount = max(-1, min(1, amount))
            self._scroll_remainder -= amount
            return amount
        return 0

    def invoke(self, context, event):
        global ACTIVE_CONSOLE_OPERATOR
        active = ACTIVE_CONSOLE_OPERATOR
        if active is not None and active is not self:
            try:
                active._finish(context, {"CANCELLED"})
            except Exception:
                pass
        ACTIVE_CONSOLE_OPERATOR = self
        self._capture_context_owner(context)
        _store_cursor_location(context, event)
        _rebuild_search_entries(context)

        if not NODE_SEARCH_ENTRIES:
            self.report({"WARNING"}, "No addable nodes found for the current node tree")
            return self._finish(context, {"CANCELLED"})

        self._query = ""
        self._selected_index = 0
        self._close_context_menu()
        self._anchor_x = event.mouse_region_x
        self._anchor_y = event.mouse_region_y
        self._tree_id = _node_tree_id(context)
        self._panel_x = None
        self._search_y = None
        self._favorites = _load_favorites_for_tree(self._tree_id)
        self._favorite_meta = _load_favorite_meta()
        self._shortcuts = _load_shortcuts_for_tree(self._tree_id)
        self._reset_shortcut_drag(context)
        self._scroll_offset = 0
        self._scroll_remainder = 0.0
        self._hovered_result_index = None
        self._keyboard_selection_active = False
        self._pending_native_transform = False
        self._resizing_width = False
        self._resize_handle_hover = False
        self._resize_live_width = None
        self._snippet_mode = False
        self._assistant = (ai_console.Assistant(sys.modules[__name__])
                           if getattr(_preferences(), "ai_enabled", False) else None)
        self._refresh_results()
        self._draw_handler = SpaceNodeEditor.draw_handler_add(self._draw_callback, (context,), "WINDOW", "POST_PIXEL")
        self._timer = context.window_manager.event_timer_add(0.2, window=context.window)
        context.window_manager.modal_handler_add(self)
        self._tag_owner_redraw(context)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        if ACTIVE_CONSOLE_OPERATOR is not self:
            return self._finish(context, {"CANCELLED"})
        if not self._owns_context(context):
            if self._assistant and self._assistant.enabled:
                return self._finish(context, {"CANCELLED"})
            if self._shortcut_press_identifier is not None or self._shortcut_animation_timer is not None:
                self._reset_shortcut_drag(context)
                self._refresh_results()
            if event.type == "TIMER":
                return {"RUNNING_MODAL"}
            if event.type == "LEFTMOUSE" and event.value == "PRESS":
                return self._finish(context, {"CANCELLED"})
            return {"PASS_THROUGH"}

        if event.type == "TIMER":
            if self._assistant:
                self._assistant.tick(self, context)
            if self._shortcut_animation_timer is not None:
                self._step_shortcut_animation(context)
            self._shortcut_drag_timer()
            self._tag_owner_redraw(context)
            return {"RUNNING_MODAL"}

        if self._shortcut_press_identifier is not None:
            return self._handle_shortcut_drag(context, event)

        if self._resizing_width:
            if event.type == "MOUSEMOVE":
                self._set_console_width_from_mouse(context, event, save=False)
                return {"RUNNING_MODAL"}
            if event.type == "LEFTMOUSE" and event.value == "RELEASE":
                self._set_console_width_from_mouse(context, event, save=True)
                self._resizing_width = False
                self._resize_live_width = None
                return {"RUNNING_MODAL"}
            if event.type == "ESC" and event.value == "PRESS":
                prefs = _preferences()
                if prefs:
                    prefs.console_width = self._resize_start_width
                self._resizing_width = False
                self._resize_live_width = None
                if context.area:
                    context.area.tag_redraw()
                return {"RUNNING_MODAL"}

        if self._placing_node and self._pending_native_transform:
            if event.value == "PRESS" and event.type == "ESC":
                return self._cancel_placement(context)
            if event.type == "LEFTMOUSE" and event.value == "RELEASE":
                self._pending_native_transform = False
                if self._start_native_node_transform(context):
                    return self._finish(context, {"FINISHED"})
            return {"RUNNING_MODAL"}

        if self._placing_node:
            if event.type == "MOUSEMOVE":
                self._move_placing_node(context, event)
                if context.area:
                    context.area.tag_redraw()
                return {"RUNNING_MODAL"}

            if event.value == "PRESS":
                if event.type == "ESC":
                    return self._cancel_placement(context)
                if event.type in {"LEFTMOUSE", "RET", "NUMPAD_ENTER"}:
                    self._move_placing_node(context, event)
                    return self._finish(context, {"FINISHED"})

            return {"RUNNING_MODAL"}

        if self._assistant and self._context_menu_kind is None:
            outcome = self._assistant.modal(self, context, event)
            if outcome is not None:
                return outcome

        if event.value == "PRESS" and event.type == "V" and (event.ctrl or event.oskey):
            clipboard = getattr(context.window_manager, "clipboard", "")
            if clipboard:
                self._query += clipboard
                self._refresh_query_results()
                if context.area:
                    context.area.tag_redraw()
            return {"RUNNING_MODAL"}

        if event.value == "PRESS" and (event.ctrl or event.oskey or event.alt):
            return {"PASS_THROUGH"}

        if event.value == "PRESS" and (event.type in {"ACCENT_GRAVE", "GRLESS"} or event.unicode in {"`", "·"}):
            self._snippet_mode = not self._snippet_mode
            self._refresh_query_results()
            if context.area:
                context.area.tag_redraw()
            return {"RUNNING_MODAL"}

        if event.unicode and not event.ctrl and not event.alt and not event.oskey and event.type not in {"RET", "NUMPAD_ENTER", "ESC", "BACK_SPACE", "DEL"}:
            self._query += event.unicode
            self._refresh_query_results()
            if context.area:
                context.area.tag_redraw()
            return {"RUNNING_MODAL"}

        if event.type in {"WHEELUPMOUSE", "WHEELDOWNMOUSE", "WHEELINMOUSE", "WHEELOUTMOUSE", "TRACKPADPAN", "MOUSEPAN"}:
            if self._context_menu_kind is not None:
                return {"RUNNING_MODAL"}
            amount = self._scroll_amount_from_event(event)
            if amount:
                self._scroll_results(amount)
                if context.area:
                    context.area.tag_redraw()
            return {"RUNNING_MODAL"}

        if event.value == "PRESS":
            if event.type in {"ESC"}:
                return self._finish(context, {"CANCELLED"})

            if event.type in {"RET", "NUMPAD_ENTER"}:
                if self._placing_node:
                    return self._finish(context, {"FINISHED"})
                return self._confirm(context, event)

            if event.type == "UP_ARROW":
                self._move_result_selection(-1)
            elif event.type == "DOWN_ARROW":
                self._move_result_selection(1)
            elif event.type == "BACK_SPACE":
                if self._snippet_mode and not self._query:
                    self._snippet_mode = False
                    self._clear_query()
                else:
                    self._query = self._query[:-1]
                    self._refresh_query_results()
            elif event.type in {"DEL", "FORWARD_DEL"}:
                if self._snippet_mode:
                    self._snippet_mode = False
                    self._clear_query()
                else:
                    self._clear_query()
            elif event.type == "LEFTMOUSE":
                if self._context_menu_kind is not None:
                    action = self._context_menu_action_from_mouse(event)
                    entry = self._results[self._context_menu_index] if self._context_menu_index is not None and self._context_menu_index < len(self._results) else None
                    if action == "REMOVE_SHORTCUT" and self._context_menu_shortcut:
                        _remove_shortcut(self._context_menu_shortcut, self._tree_id)
                        self._shortcuts = _load_shortcuts_for_tree(self._tree_id)
                        self._refresh_results()
                    elif action == "FAVORITE":
                        self._set_favorite(self._context_menu_index, True)
                    elif action == "UNFAVORITE":
                        self._set_favorite(self._context_menu_index, False)
                    elif action == "REMOVE_SNIPPET":
                        self._remove_snippet_result(self._context_menu_index)
                        self._close_context_menu()
                    elif action == "SHORTCUT" and entry:
                        saved = _add_shortcut(entry.identifier, self._tree_id, entry.label)
                        self._close_context_menu()
                        if saved:
                            self._favorite_meta = _load_favorite_meta()
                            self._shortcuts = _load_shortcuts_for_tree(self._tree_id)
                            self._clear_query()
                        else:
                            self.report({"ERROR"}, _ui_text("Could not save shortcut; settings were not changed"))
                    elif action == "RESET_WIDTH":
                        prefs = _preferences()
                        if prefs:
                            prefs.console_width = PANEL_WIDTH
                        self._close_context_menu()
                    else:
                        self._close_context_menu()
                        if not self._mouse_in_panel(event):
                            return self._finish(context, {"CANCELLED"})
                    if context.area:
                        context.area.tag_redraw()
                    return {"RUNNING_MODAL"}

                if self._resize_handle_from_mouse(event):
                    self._resizing_width = True
                    self._resize_handle_hover = True
                    self._resize_start_mouse_x = event.mouse_region_x
                    self._resize_start_width = _console_width()
                    self._resize_live_width = self._resize_start_width
                    self._close_context_menu()
                    return {"RUNNING_MODAL"}

                if self._clear_button_from_mouse(event):
                    self._clear_query()
                    if context.area:
                        context.area.tag_redraw()
                    return {"RUNNING_MODAL"}

                index = self._row_index_from_mouse(event)
                if index is not None:
                    self._selected_index = index
                    self._hovered_result_index = index
                    self._keyboard_selection_active = False
                    if self._showing_shortcuts():
                        self._shortcut_press_identifier = self._results[index].identifier
                        self._shortcut_press_mouse = (event.mouse_region_x, event.mouse_region_y)
                        self._shortcut_drag_mouse = self._shortcut_press_mouse
                        self._shortcut_dragging = False
                        self._shortcut_press_time = time.monotonic()
                        self._shortcut_next_scroll_time = self._shortcut_press_time + 0.2
                        row_y = self._rows_top - (index - self._scroll_offset + 1) * self._row_height
                        self._shortcut_grab_offset = event.mouse_region_y - row_y
                        self._start_shortcut_animation(context)
                        self._tag_owner_redraw(context)
                        return {"RUNNING_MODAL"}
                    return self._confirm(context, event)
                if not self._mouse_in_panel(event):
                    return self._finish(context, {"CANCELLED"})
            elif event.type == "RIGHTMOUSE":
                if not self._mouse_in_panel(event):
                    return self._finish(context, {"CANCELLED"})
                if self._resize_handle_from_mouse(event):
                    self._open_resize_context_menu(event)
                    if context.area:
                        context.area.tag_redraw()
                    return {"RUNNING_MODAL"}
                index = self._row_index_from_mouse(event)
                if self._showing_shortcuts() and index is not None:
                    self._selected_index = index
                    self._open_shortcut_context_menu(event, self._results[index].identifier)
                    if context.area:
                        context.area.tag_redraw()
                    return {"RUNNING_MODAL"}
                index = self._row_index_from_mouse(event)
                if index is not None:
                    self._selected_index = index
                    self._hovered_result_index = index
                    self._keyboard_selection_active = False
                self._open_context_menu(event, index, context)
            elif event.type == "MOUSEMOVE":
                if self._context_menu_kind is not None:
                    self._update_context_menu_hover(event)
                    if context.area:
                        context.area.tag_redraw()
                    return {"RUNNING_MODAL"}

                index = self._row_index_from_mouse(event)
                self._hovered_result_index = index
                if index is not None:
                    self._selected_index = index
                    self._keyboard_selection_active = False

            if context.area:
                context.area.tag_redraw()
            return {"RUNNING_MODAL"}

        if event.type == "MOUSEMOVE":
            if self._context_menu_kind is not None:
                old_hover = self._context_menu_hover
                self._update_context_menu_hover(event)
                if old_hover != self._context_menu_hover and context.area:
                    context.area.tag_redraw()
                return {"RUNNING_MODAL"}

            old_resize_hover = self._resize_handle_hover
            self._resize_handle_hover = self._resize_handle_from_mouse(event)
            index = self._row_index_from_mouse(event)
            old_result_hover = self._hovered_result_index
            self._hovered_result_index = index
            if index is not None:
                self._keyboard_selection_active = False
            if index is not None and index != self._selected_index:
                self._selected_index = index
                if context.area:
                    context.area.tag_redraw()
            elif old_result_hover != self._hovered_result_index and context.area:
                context.area.tag_redraw()
            if old_resize_hover != self._resize_handle_hover and context.area:
                context.area.tag_redraw()

        return {"RUNNING_MODAL"}

    def _draw_callback(self, context):
        if ACTIVE_CONSOLE_OPERATOR is not self or not self._owns_context(context):
            return
        if not context.region:
            return
        self._draw_panel(context)
        if self._assistant and self._context_menu_kind is None:
            self._assistant.draw_switch(self, _ui_scale())

    def _draw_panel(self, context):
        region = context.region
        if not region:
            return

        scale = _ui_scale()
        padding = _scaled(PANEL_PADDING, scale)
        search_height = _scaled(SEARCH_HEIGHT, scale)
        row_height = _scaled(ROW_HEIGHT, scale)
        gap = _scaled(6, scale)
        radius = _scaled(5, scale)
        # Overlapping tool shelves and the N sidebar are inside WINDOW's pixel bounds.
        left_bound, right_bound = 0, region.width
        for pane in getattr(getattr(context, "area", None), "regions", ()):
            if pane.width <= 1:
                continue
            if pane.type == "UI" and pane.x > region.x:
                right_bound = min(right_bound, pane.x - region.x)
            elif pane.type == "TOOLS":
                left_bound = max(left_bound, pane.x + pane.width - region.x)
        if right_bound - left_bound < 160:
            left_bound, right_bound = 0, region.width
        width = min(_scaled(self._console_width_for_draw(), scale), right_bound - left_bound - _scaled(12, scale))
        has_query = bool(_normalize(self._search_query())) or self._snippet_mode
        search_width = width - padding * 2
        resize_gutter_width = max(_scaled(2, scale), 3)
        search_field_width = max(_scaled(80, scale), search_width - resize_gutter_width)
        show_rows = has_query or bool(self._results)

        if self._panel_x is None:
            self._panel_x = self._anchor_x - padding - search_width * 0.75
        if self._search_y is None:
            self._search_y = self._anchor_y - search_height / 2

        x = min(max(left_bound + 1, self._panel_x), max(left_bound + 1, right_bound - width - 1))
        preferred_rows_below = min(4, MAX_RESULTS)
        min_search_y = padding + gap + preferred_rows_below * row_height
        search_y = min(max(min_search_y, self._search_y), region.height - padding - search_height)
        field_x = x + padding
        field_right = field_x + search_field_width
        if self._assistant:
            search_field_width -= _scaled(ai_console.SWITCH_SPACE, scale)
        self._search_field_rect = (field_x, search_y, search_field_width, search_height)
        if self._assistant and self._assistant.enabled:
            self._assistant.draw(self, context, x, width, scale, left_bound, right_bound)
            return
        more_height = _scaled(12, scale)
        max_rows_below = max(1, int((search_y - gap - padding - more_height) // row_height))
        visible_limit = min(MAX_RESULTS, max_rows_below)
        self._visible_limit = visible_limit
        self._scroll_offset = min(self._scroll_offset, max(0, len(self._results) - visible_limit))
        rows = min(visible_limit, max(0, len(self._results) - self._scroll_offset))
        empty_rows = 1 if has_query and not self._results else 0
        height = padding * 2 + search_height + (gap + max(rows, empty_rows) * row_height if show_rows else 0) + (more_height if show_rows and len(self._results) > rows else 0)
        y = search_y + search_height + padding - height
        self._panel_rect = (x, y, width, height)
        self._padding = padding
        self._search_height = search_height
        self._row_height = row_height
        resize_handle_width = max(_scaled(6, scale), 8)
        handle_width = max(1, _scaled(1, scale))
        handle_x = field_right + (x + width - field_right - handle_width) / 2
        self._resize_handle_rect = (handle_x - resize_handle_width / 2, search_y, resize_handle_width + _scaled(4, scale), search_height)

        _draw_rounded_panel(x, y, width, height, radius, PANEL_BACKGROUND)
        resize_active = self._resizing_width or self._resize_handle_hover
        handle_color = (0.30, 0.30, 0.32, 0.72 if resize_active else 0.28)
        _draw_rounded_panel(field_x, search_y, search_field_width, search_height, max(4, radius - 1), FIELD_BACKGROUND, BORDER_COLOR)
        _draw_rounded_rect(handle_x, search_y + _scaled(3, scale), handle_width, max(0, search_height - _scaled(6, scale)), max(1, _scaled(1, scale)), handle_color)

        placeholder = _ui_text("Search nodes...")
        preedit = getattr(self, "_ime_preedit", "")
        display_query = (self._query + preedit).replace("\n", " ")
        query_text = display_query if display_query else placeholder
        query_color = TEXT_COLOR if display_query else SECONDARY_TEXT_COLOR
        query_size, text_y = _input_text_metrics(display_query, search_y, search_height, scale)
        query_x = _draw_input_icon(field_x, search_y, search_height, scale)
        if self._snippet_mode:
            tag_text = _ui_text("Snippet Node")
            tag_size = _scaled(11, scale)
            tag_pad_x = _scaled(7, scale)
            tag_width = _text_width(tag_text, tag_size) + tag_pad_x * 2
            tag_height = _scaled(17, scale)
            tag_x = query_x
            tag_y = search_y + (search_height - tag_height) / 2
            tag_base = _snippet_node_color()
            tag_fill = _blend_color(tag_base, 0.38, FIELD_BACKGROUND)
            tag_border = _blend_color(tag_base, 0.62, FIELD_BACKGROUND)
            _draw_rounded_panel(tag_x, tag_y, tag_width, tag_height, max(3, radius - 2), tag_fill, tag_border)
            _draw_text(tag_text, tag_x + tag_pad_x, tag_y + _scaled(4, scale), tag_size, SECONDARY_TEXT_COLOR)
            query_x = tag_x + tag_width + _scaled(8, scale)
        text_x = query_x if display_query else query_x + _scaled(9, scale)
        clear_size = max(_scaled(13, scale), 12)
        clear_x = x + padding + search_field_width - clear_size - _scaled(6, scale)
        clear_y = search_y + (search_height - clear_size) / 2
        if self._query:
            self._clear_button_rect = (clear_x - _scaled(4, scale), clear_y - _scaled(4, scale), clear_size + _scaled(8, scale), clear_size + _scaled(8, scale))
            text_max_width = max(0, clear_x - text_x - _scaled(10, scale))
        else:
            self._clear_button_rect = (0, 0, 0, 0)
            text_max_width = search_field_width - (text_x - (x + padding)) - _scaled(6, scale)
        _draw_text(_clip_text(query_text, text_max_width, query_size), text_x, text_y, query_size, query_color)
        caret_x = query_x + min(_text_width(display_query, query_size), text_max_width) + _scaled(2, scale)
        if getattr(self, "_ime_session", None) is not None:
            self._ime_caret_rect = (region.x + caret_x, region.y + search_y,
                                    max(1, _scaled(1, scale)), search_height)
        if preedit:
            start_x = query_x + min(_text_width(self._query, query_size), text_max_width)
            _draw_rect(start_x, text_y - _scaled(2, scale), max(0, caret_x - start_x),
                       max(1, _scaled(1, scale)), SECONDARY_TEXT_COLOR)
        if int(time.monotonic() * 2) % 2 == 0:
            cursor_x = caret_x
            _draw_rect(cursor_x, search_y + _scaled(5, scale), max(1, _scaled(1, scale)), search_height - _scaled(10, scale), TEXT_COLOR)
        if self._query:
            _draw_rounded_rect(clear_x, clear_y, clear_size, clear_size, clear_size / 2, (0.235, 0.235, 0.25, 0.86))
            _draw_centered_text("x", clear_x, clear_y, clear_size, clear_size, max(9, _scaled(9, scale)), (0.52, 0.52, 0.54, 0.90))

        category_color_mode = _category_color_mode()

        def draw_context_menu():
            if self._context_menu_kind is None:
                return
            menu_x, menu_y, menu_width, menu_height = self._context_menu_rect
            labels = self._context_menu_items()
            menu_row_height = menu_height / len(labels)
            _draw_rounded_panel(menu_x, menu_y, menu_width, menu_height, radius, PANEL_BACKGROUND)
            for index, (action, label) in enumerate(labels):
                row_y = menu_y + menu_height - (index + 1) * menu_row_height
                if self._context_menu_hover == action:
                    _draw_rounded_panel(menu_x + 4, row_y + 3, menu_width - 8, menu_row_height - 6, max(3, radius - 2), HIGHLIGHT_COLOR, HIGHLIGHT_BORDER_COLOR)
                text_y_offset = CONTEXT_MENU_TEXT_Y_OFFSET + (2.5 if self._context_menu_kind == "RESIZE" else 0)
                _draw_text_vcenter(label, menu_x + _scaled(12, scale), row_y + _scaled(text_y_offset, scale), menu_row_height, _scaled(13, scale), TEXT_COLOR)

        def draw_resize_hint():
            if not resize_active:
                return
            handle_width = max(1, _scaled(1, scale))
            _draw_rounded_rect(handle_x, search_y + _scaled(3, scale), handle_width, max(0, search_height - _scaled(6, scale)), max(1, _scaled(1, scale)), handle_color)

        rows_top = search_y - gap
        self._rows_top = rows_top
        if not show_rows:
            draw_resize_hint()
            draw_context_menu()
            return

        if not self._results:
            empty_text = _ui_text("No snippet nodes") if self._snippet_mode else _ui_text("No results found")
            _draw_text(empty_text, x + padding + _scaled(8, scale), rows_top - _scaled(20, scale), _scaled(13, scale), TEXT_COLOR)
            draw_resize_hint()
            draw_context_menu()
            return

        shortcut_rows = self._showing_shortcuts()
        visible_results = list(enumerate(self._results[self._scroll_offset:self._scroll_offset + visible_limit]))
        # Draw the lifted row last so it stays above the smoothly moving neighbors.
        if self._shortcut_dragging:
            for visible_index, entry in visible_results:
                if entry.identifier == self._shortcut_press_identifier:
                    slot_y = rows_top - (visible_index + 1) * row_height
                    _draw_rounded_panel(x + padding, slot_y + _scaled(2, scale), search_width,
                                        row_height - _scaled(4, scale), max(3, radius - 2),
                                        (0.08, 0.08, 0.085, 1.0), (0.22, 0.22, 0.24, 0.65))
                    break
            visible_results.sort(key=lambda item: item[1].identifier == self._shortcut_press_identifier)
        for visible_index, entry in visible_results:
            index = self._scroll_offset + visible_index
            row_y = rows_top - (visible_index + 1) * row_height
            is_pressed = entry.identifier == self._shortcut_press_identifier
            is_floating = is_pressed and self._shortcut_dragging
            is_sliding = False
            if is_floating:
                row_y = self._shortcut_floating_y()
                _draw_rounded_rect(x + padding, row_y - _scaled(1, scale), search_width,
                                   row_height, radius, (0.0, 0.0, 0.0, 0.28))
            elif shortcut_rows:
                offset = (self._shortcut_row_offsets or {}).get(entry.identifier, 0.0)
                is_sliding = abs(offset) > 0.25
                bottom = rows_top - rows * row_height
                row_y = max(bottom, min(rows_top - row_height, row_y + offset))
            is_selected = self._keyboard_selection_active and index == self._selected_index
            is_hovered = index == self._hovered_result_index
            context_menu_target = self._context_menu_kind == "RESULT" and self._context_menu_index == index
            context_menu_dimmed = self._context_menu_kind == "RESULT" and self._context_menu_index is not None and not context_menu_target
            if self._context_menu_kind == "SHORTCUT":
                context_menu_target = self._context_menu_shortcut == entry.identifier
                context_menu_dimmed = not context_menu_target
            is_emphasized = is_selected or is_hovered or context_menu_target or is_pressed
            is_favorite = entry.identifier in self._favorites
            row_highlight = HIGHLIGHT_COLOR
            if is_pressed:
                press_progress = min(1.0, max(0.0, (time.monotonic() - self._shortcut_press_time) / 0.12))
                press_progress = press_progress * press_progress * (3 - 2 * press_progress)
                row_highlight = _blend_color((0.32, 0.32, 0.34, 1.0), press_progress, HIGHLIGHT_COLOR)
            if is_floating or is_sliding:
                _draw_rounded_rect(x + padding, row_y + _scaled(2, scale), search_width,
                                   row_height - _scaled(4, scale), max(3, radius - 2), PANEL_BACKGROUND)

            row_text_y = row_y + _scaled(7, scale)
            category_x = x + padding + _scaled(10, scale)
            fav_width = _scaled(12, scale)
            fav_height = _scaled(18, scale)
            fav_x = x + width - padding - fav_width - _scaled(8, scale)
            grip_x = x + width - padding - _scaled(18, scale)
            if shortcut_rows:
                fav_x -= _scaled(18, scale)
            fade_width = _scaled(46, scale)
            fade_x = fav_x - fade_width
            label_size = _scaled(13, scale)
            category_size = label_size
            display_category, display_label = _display_parts(entry)
            display_category = _display_category_label(display_category)
            category_text = f"{display_category} ▸"
            category_text = category_text.replace(" > ", " ▸ ")
            category_budget = max(0, fav_x - category_x)
            if entry.language != "zh_HANS":
                # Translated paths can be much longer than their English names.
                category_budget *= 0.45
            category_text = _clip_text(category_text, category_budget, category_size)
            category_width = _text_width(category_text, category_size)
            label_gap = _scaled(10, scale)
            block_gap = _scaled(7, scale)
            label_x = category_x + category_width + label_gap
            label_max_width = max(0, fav_x - label_x)
            block_y = row_y + _scaled(2, scale)
            block_height = row_height - _scaled(4, scale)
            block_radius = max(3, radius - 2)
            category_block_x = x + padding
            category_block_width = max(_scaled(36, scale), label_x - category_block_x - block_gap)
            label_block_x = label_x - _scaled(3, scale)
            label_block_width = max(0, x + padding + search_width - label_block_x)
            row_category_color_mode = "BLOCK" if entry.kind == "SNIPPET" else category_color_mode
            if row_category_color_mode == "BLOCK":
                category_fill, category_border = _entry_type_colors(entry, active=is_emphasized)
                category_fill = (category_fill[0], category_fill[1], category_fill[2], 1.0)
                category_border = (category_border[0], category_border[1], category_border[2], 1.0)
                _draw_rounded_panel(category_block_x, block_y, category_block_width, block_height, block_radius, category_fill, category_border)
            if is_emphasized and row_category_color_mode == "BLOCK":
                _draw_rounded_panel(label_block_x, block_y, label_block_width, block_height, block_radius, row_highlight, HIGHLIGHT_BORDER_COLOR)
            elif is_emphasized:
                _draw_rounded_panel(category_block_x, block_y, search_width, block_height, block_radius, row_highlight, HIGHLIGHT_BORDER_COLOR)
            if row_category_color_mode == "LINE":
                line_width = max(2, _scaled(3, scale))
                line_height = block_height - _scaled(2, scale)
                line_y = block_y + (block_height - line_height) / 2
                base_color = _entry_base_type_color(entry)
                line_color = _blend_color(base_color, 0.95 if is_emphasized else 0.82, PANEL_BACKGROUND)
                _draw_rounded_rect(category_block_x, line_y, line_width, line_height, max(1, line_width / 2), (line_color[0], line_color[1], line_color[2], 0.95))

            secondary_row_color = MUTED_TEXT_COLOR if is_emphasized else SECONDARY_TEXT_COLOR
            _draw_text(category_text, category_x, row_text_y, category_size, secondary_row_color)
            _draw_label_text(display_label, label_x, row_text_y, label_max_width, label_size, secondary_row_color)
            fade_color = row_highlight if is_emphasized else PANEL_BACKGROUND
            _draw_horizontal_fade(fade_x, block_y, fade_width, block_height, fade_color, steps=10)
            _draw_right_rounded_fill(fav_x, block_y, max(0, x + width - padding - fav_x), block_height, block_radius, fade_color)
            if is_favorite:
                fav_y = row_y + (row_height - fav_height) / 2
                favorite_strength = 0.66 if is_emphasized else 0.5
                _draw_rounded_rect(fav_x, fav_y, fav_width, fav_height, max(3, radius - 2), _multiply_color(secondary_row_color, favorite_strength))
            if shortcut_rows:
                _draw_drag_grip(grip_x, row_y + row_height / 2, scale, active=is_emphasized)
            if context_menu_dimmed:
                _draw_rounded_rect(x + padding, block_y, search_width, block_height, block_radius, CONTEXT_MENU_DIM_COLOR)

        if show_rows and len(self._results) > self._scroll_offset + rows:
            _draw_text("▼", x + width / 2 - _scaled(4, scale), y + _scaled(4, scale), _scaled(12, scale), TEXT_COLOR)

        draw_resize_hint()
        draw_context_menu()


class NODECONSOLE_OT_RefreshAssetIndex(Operator):
    bl_idname = "node_console.refresh_asset_index"
    bl_label = "Refresh Asset Index"
    bl_description = "Scan Blender asset node groups and cache them for fast search"
    bl_options = {"INTERNAL"}

    def execute(self, _context):
        count = _refresh_asset_index()
        self.report({"INFO"}, _ui_text("Node Console cached {count} asset node groups").format(count=count))
        return {"FINISHED"}


class NODECONSOLE_OT_ResetConsoleWidth(Operator):
    bl_idname = "node_console.reset_console_width"
    bl_label = "Reset Width"
    bl_description = "Reset Node Console width to the default value"
    bl_options = {"INTERNAL"}

    def execute(self, _context):
        prefs = _preferences()
        if prefs:
            prefs.console_width = PANEL_WIDTH
        return {"FINISHED"}


class NODECONSOLE_OT_ResetConsoleSize(Operator):
    bl_idname = "node_console.reset_console_size"
    bl_label = "Reset Size"
    bl_description = "Reset Node Console size to the platform default value"
    bl_options = {"INTERNAL"}

    def execute(self, _context):
        prefs = _preferences()
        if prefs:
            prefs.ui_scale = 0.8 if sys.platform == "win32" else 1.0
        return {"FINISHED"}


class NODECONSOLE_OT_SaveSnippet(Operator):
    bl_idname = "node_console.save_snippet"
    bl_label = "Save Snippet Node"
    bl_description = "Save selected nodes as a reusable Node Console snippet"
    bl_options = {"REGISTER", "UNDO"}

    snippet_name: StringProperty(
        translation_context=ui_translations.CONTEXT,
        name="Snippet Node Name",
        description="Name used to search this snippet",
        default="",
    )
    category: EnumProperty(
        translation_context=ui_translations.CONTEXT,
        name="Snippet Node Category",
        description="Category color and grouping for this snippet",
        items=_snippet_category_enum_items,
        default=SNIPPET_CATEGORY_NONE[0][3],
    )
    category_tree_id: StringProperty(translation_context=ui_translations.CONTEXT, options={"HIDDEN", "SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        tree = _current_edit_tree(context)
        return bool(tree and any(getattr(node, "select", False) for node in tree.nodes))

    def invoke(self, context, _event):
        global ACTIVE_SNIPPET_DIALOG
        tree = _current_edit_tree(context)
        if not tree:
            return {"CANCELLED"}
        included, top_units = _selected_snippet_seed_nodes(tree)
        if not included:
            self.report({"WARNING"}, _ui_text("Select nodes to save as a snippet"))
            return {"CANCELLED"}
        frames = [node for node in top_units if getattr(node, "type", "") == "FRAME" or getattr(node, "bl_idname", "") == "NodeFrame"]
        if len(frames) == 1 and not _top_units_need_outer_frame(top_units):
            label = getattr(frames[0], "label", "") or getattr(frames[0], "name", "")
            self.snippet_name = label if label != "Frame" else ""
        tree_id = tree.bl_idname
        self.category_tree_id = tree_id
        self.category = _coerce_snippet_category_for_tree(_snippet_default_category(tree, included, tree_id), tree_id)
        ACTIVE_SNIPPET_DIALOG = self
        try:
            return context.window_manager.invoke_props_dialog(self, width=270)
        except Exception:
            ACTIVE_SNIPPET_DIALOG = None
            raise

    def cancel(self, _context):
        global ACTIVE_SNIPPET_DIALOG
        if ACTIVE_SNIPPET_DIALOG is self:
            ACTIVE_SNIPPET_DIALOG = None

    def draw(self, _context):
        layout = self.layout
        for prop_name, label in (("snippet_name", "Name"), ("category", "Category")):
            row = layout.row()
            split = row.split(factor=0.24, align=True)
            split.label(text=_ui_text(label))
            control_row = split.row(align=True)
            control_row.scale_x = 0.76
            try:
                control_row.prop(self, prop_name, text="")
            except Exception:
                control_row.label(text=getattr(self, prop_name, ""))

    def execute(self, context):
        self.cancel(context)
        name = self.snippet_name.strip()
        if not name:
            self.report({"WARNING"}, _ui_text("Name is required"))
            return {"CANCELLED"}
        tree = _current_edit_tree(context)
        if not tree:
            return {"CANCELLED"}
        tree_id = _node_tree_id(context)
        self.category = _coerce_snippet_category_for_tree(getattr(self, "category", "NONE"), tree_id)
        selected, _top_units = _selected_snippet_seed_nodes(tree)
        original_nodes = {node: (node.parent, node.location.copy(), node.label) for node in selected}
        nodes, root_frame = _ensure_snippet_frame(tree, name)
        if not nodes or root_frame is None:
            self.report({"WARNING"}, _ui_text("Select nodes to save as a snippet"))
            return {"CANCELLED"}

        def restore_frame():
            # A cancelled save must not leave an un-undoable new frame or label.
            for node, (parent, location, label) in original_nodes.items():
                node.parent = parent
                node.location = location
                node.label = label
            if root_frame not in original_nodes:
                tree.nodes.remove(root_frame)

        payload = _serialize_snippet_nodes(tree, nodes, root_frame)
        content_hash = _snippet_content_hash(payload)
        snippets = _load_snippets()
        for snippet in snippets:
            if snippet.get("tree_type") == tree_id and snippet.get("content_hash") == content_hash:
                restore_frame()
                duplicate_name = str(snippet.get("name") or _ui_text("Snippet Node"))
                self.report(
                    {"WARNING"},
                    f"{_ui_text('This snippet already exists')}: {_ui_text('Existing snippet')} {duplicate_name}",
                )
                return {"CANCELLED"}
        snippets.append({
            "id": _snippet_identifier(),
            "name": name,
            "category": self.category,
            "tree_type": tree_id,
            "content_hash": content_hash,
            "created_at": time.time(),
            "updated_at": time.time(),
            "payload": payload,
        })
        try:
            _save_snippets(snippets)
        except (OSError, ValueError, TypeError) as exc:
            restore_frame()
            self.report({"ERROR"}, f"{_ui_text('Could not save snippet library')}: {exc}")
            return {"CANCELLED"}
        if context.area:
            context.area.tag_redraw()
        self.report({"INFO"}, f"{_ui_text('Save Snippet Node')}: {name}")
        return {"FINISHED"}


class NODECONSOLE_OT_RemoveSnippet(Operator):
    bl_idname = "node_console.remove_snippet"
    bl_label = "Remove Snippet Node"
    bl_description = "Remove this saved Node Console snippet"
    bl_options = {"INTERNAL"}

    snippet_id: StringProperty(translation_context=ui_translations.CONTEXT, default="")

    def execute(self, context):
        snippet_id = self.snippet_id
        snippets = [snippet for snippet in _load_snippets() if snippet.get("id") != snippet_id]
        try:
            _save_snippets(snippets)
        except (OSError, ValueError, TypeError) as exc:
            self.report({"ERROR"}, f"{_ui_text('Could not save snippet library')}: {exc}")
            return {"CANCELLED"}
        if context.area:
            context.area.tag_redraw()
        return {"FINISHED"}


class NODECONSOLE_OT_RemoveFavorite(Operator):
    bl_idname = "node_console.remove_favorite"
    bl_label = "Remove Favorite"
    bl_description = "Remove this node from Node Console favorites"
    bl_options = {"INTERNAL"}

    identifier: StringProperty(translation_context=ui_translations.CONTEXT)
    tree_id: StringProperty(translation_context=ui_translations.CONTEXT, default="")

    def execute(self, _context):
        _remove_favorite(self.identifier, self.tree_id)
        return {"FINISHED"}


class NODECONSOLE_OT_RemoveShortcut(Operator):
    bl_idname = "node_console.remove_shortcut"
    bl_label = "Remove Shortcut"
    bl_description = "Remove this node shortcut"
    bl_options = {"INTERNAL"}

    identifier: StringProperty(translation_context=ui_translations.CONTEXT)
    tree_id: StringProperty(translation_context=ui_translations.CONTEXT, default="")

    def execute(self, _context):
        _remove_shortcut(self.identifier, self.tree_id)
        return {"FINISHED"}


class NODECONSOLE_OT_MoveShortcut(Operator):
    bl_idname = "node_console.move_shortcut"
    bl_label = "Move Shortcut"
    bl_description = "Move this shortcut"
    bl_options = {"INTERNAL"}

    identifier: StringProperty(translation_context=ui_translations.CONTEXT)
    direction: StringProperty(translation_context=ui_translations.CONTEXT, default="UP")
    tree_id: StringProperty(translation_context=ui_translations.CONTEXT, default="")

    def execute(self, _context):
        _move_shortcut(self.identifier, -1 if self.direction == "UP" else 1, self.tree_id)
        return {"FINISHED"}


def _update_status_text():
    state = UPDATE_STATUS.get("state", "idle")
    messages = {
        "checking": "Checking GitHub...",
        "downloading": "Downloading update...",
        "waiting": "Finish the current node operation to update",
        "waiting_reload": "Finish the current node operation to update",
        "reloading": "Activating update...",
        "current": "Already up to date",
        "available": "Select a version to install",
        "empty": "No compatible releases found",
        "installed": "Restart Blender to activate",
        "updated": "Updated and active",
    }
    errors = {
        "offline": "Enable Allow Online Access in Blender Preferences > System",
        "network_error": "GitHub connection failed; try again later",
        "rate_limit": "GitHub request limit reached; try again later",
        "no_release": "No published release found",
        "missing_package": "Release has no matching installation ZIP",
        "invalid_release": "Invalid release information",
        "invalid_package": "Invalid installation package; nothing replaced",
        "incompatible_blender": "This update requires a newer Blender",
        "development_install": "Cannot update a source checkout; install the release ZIP first",
        "unsafe_install": "Installation path is not safe to replace",
        "permission_error": "Cannot write the installation folder",
        "protected_data": "Update conflicts with a custom data file",
        "changed_install": "Installed files changed; restart Blender before updating",
        "reload_rolled_back": "Update activation failed; previous version restored",
        "reload_failed": "Could not restore the add-on; restart Blender and check the backup",
        "changed_release": "Release changed; check for updates again",
        "selection_changed": "Selection changed; confirm the version again",
    }
    text = errors.get(UPDATE_STATUS.get("code"), "Update failed; previous files retained") if state == "error" else messages.get(state, "")
    label = _ui_text(text)
    if state in {"downloading", "installed", "updated"} and UPDATE_STATUS.get("version"):
        label += f" (v{UPDATE_STATUS['version']})"
    return label


def _draw_update_header(layout, context):
    state = UPDATE_STATUS.get("state", "idle")
    title = f"Node Console v{ADDON_VERSION}"
    # The selector already conveys the normal state; only show actionable status.
    status_text = "" if state in {"idle", "available", "current", "updated"} else _update_status_text()
    # Split factors use layout coordinates, not pixels after Preferences zoom.
    preferences = getattr(context, "preferences", None)
    system = getattr(preferences, "system", None)
    scale = getattr(system, "ui_scale", _resolution_scale())
    styles = getattr(preferences, "ui_styles", None)
    if styles:
        scale *= max(1.0, styles[0].widget.points / 11.0)
    font_size = _scaled(13, scale)
    region = getattr(context, "region", None)
    region_width = getattr(region, "width", 800)
    view = getattr(region, "view2d", None)
    if view is not None:
        left_x, _ = view.region_to_view(0, 0)
        right_x, _ = view.region_to_view(region_width, 0)
        if right_x > left_x:
            region_width = right_x - left_x
    available_width = max(120 * scale, region_width - 48 * scale)
    prefs = _preferences()
    # Keep Beta at the end of the left half so the selector owns the right half.
    update_label = _ui_text("Update")
    beta_width = 50 * scale
    buttons_width = max(70 * scale, _text_width(update_label, font_size) + 44 * scale)
    minimum_controls_width = 145 * scale + buttons_width
    title_width = _text_width(title, font_size)
    single_row = max(title_width + 120 * scale + beta_width, minimum_controls_width) + 12 * scale <= available_width / 2
    controls_width = available_width / 2 if single_row else available_width

    header = layout.split(factor=0.5, align=False) if single_row else layout.row()
    beta = None
    if single_row and prefs is not None:
        left = header.split(factor=1 - beta_width / controls_width, align=True)
        identity = left.row(align=True)
        beta = left.row(align=True)
    else:
        identity = header.row(align=True)
    identity.alignment = "LEFT"
    name = identity.row(align=True)
    # Native labels measure their own font, DPI and Preferences view zoom.
    name.alignment = "LEFT"
    name.label(text=title)
    status = identity.row(align=True)
    status.alert = state == "error"
    status.enabled = state == "error"
    status.label(text=status_text)
    actions = (header if single_row else layout).row(align=True)
    controls_enabled = UPDATE_JOB is None and state not in {"installed", "reloading", "waiting_reload"}
    if prefs is not None:
        if beta is None:
            fields = actions.split(factor=min(0.4, beta_width / controls_width), align=True)
            beta = fields.row(align=True)
            actions = fields
            controls_width -= beta_width
        beta.alignment = "LEFT"
        beta.enabled = controls_enabled
        beta.prop(prefs, "accept_beta_updates", text="Beta", translate=False)
        remaining = actions.split(factor=max(0.25, 1 - buttons_width / max(scale, controls_width)), align=True)
        selector = remaining.row(align=True)
        selector.enabled = controls_enabled
        selector.prop(prefs, "update_release", text="")
        buttons = remaining.row(align=True)
    else:
        buttons = actions
    controls = buttons.row(align=True)
    controls.enabled = controls_enabled
    refresh = controls.row(align=True)
    refresh.ui_units_x = 4.5
    refresh.operator(NODECONSOLE_OT_UpdateAddon.bl_idname, text=update_label, icon="FILE_REFRESH", translate=False)
    if prefs is not None:
        install = controls.row(align=True)
        install.operator_context = "INVOKE_DEFAULT"
        install.operator(NODECONSOLE_OT_InstallRelease.bl_idname, text="", icon="IMPORT")


def _accept_beta_updates():
    return bool(getattr(_preferences(), "accept_beta_updates", False))


def _release_label(release):
    channel = _ui_text("Stable")
    if release["prerelease"]:
        channel = "RC" if "-rc." in release["version"] else "Alpha" if "-alpha." in release["version"] else "Beta"
    elif addon_updater.version_key(release["version"]) < addon_updater.version_key(ADDON_VERSION):
        channel = _ui_text("Older Stable")
    if release["version"] == ADDON_VERSION:
        channel = _ui_text("Installed")
    summary = release.get("summary", {})
    language = _ui_language()
    highlight = summary.get(language)
    if not highlight:
        historical = addon_updater.RELEASE_HIGHLIGHTS.get(release["version"])
        highlight = (_ui_text(historical) if historical else
                     _ui_text(summary["en"]) if summary.get("en") else
                     summary.get("zh") or _ui_text("See release notes"))
    if language == "zh":
        return f"{release['version']}（{highlight}，{channel}）"
    return f"{release['version']} ({highlight}; {channel})"


def _installed_release_label():
    return _release_label({"version": ADDON_VERSION, "prerelease": "-" in ADDON_VERSION})


def _update_release_items(_self, _context):
    items = [(item["tag"], _release_label(item),
              _release_label(item) + (". " + _ui_text("This will install an older version")
              if addon_updater.version_key(item["version"]) < addon_updater.version_key(ADDON_VERSION) else ""), index + 1)
             for index, item in enumerate(UPDATE_RELEASES)
             if not item["prerelease"] or _accept_beta_updates()]
    if not any(addon_updater.version_key(item["version"]) >= addon_updater.version_key(ADDON_VERSION) for item in UPDATE_RELEASES
               if not item["prerelease"] or _accept_beta_updates()):
        # This is the installed version, not an invented downloadable release.
        items = items[:addon_updater.RELEASE_CHOICE_LIMIT - 1]
        items.insert(0, ("NONE", _installed_release_label(),
                        _installed_release_label() + ". " +
                        _ui_text("Currently installed; check for updates to refresh the list"), 0))
    items.append((OTHER_RELEASES, _ui_text("Other Versions"), _ui_text("Open all releases on GitHub"), 1000))
    # Dynamic enum strings must outlive Blender's RNA references.
    key = tuple(items)
    return UPDATE_ENUM_CACHE.setdefault(key, items)


def _update_release_changed(self, context):
    global UPDATE_LAST_SELECTION
    if self.update_release != OTHER_RELEASES:
        UPDATE_LAST_SELECTION = self.update_release
        return
    choices = [item[0] for item in _update_release_items(self, context) if item[0] != OTHER_RELEASES]
    # This menu command is not an install target; retain the user's selection.
    self.update_release = UPDATE_LAST_SELECTION if UPDATE_LAST_SELECTION in choices else choices[0]
    if not PREFERENCES_LOADING:
        bpy.ops.wm.url_open(url=RELEASES_PAGE_URL)


def _selected_update_release():
    tag = getattr(_preferences(), "update_release", "NONE")
    return next((item for item in UPDATE_RELEASES if item["tag"] == tag
                 and (not item["prerelease"] or _accept_beta_updates())), None)


def _set_update_releases(releases):
    global UPDATE_RELEASES
    UPDATE_RELEASES = addon_updater.recent_releases(releases, _accept_beta_updates())
    prefs = _preferences()
    if prefs is not None:
        # Never default to a downgrade, including stale/incomplete GitHub results.
        current = addon_updater.version_key(ADDON_VERSION)
        prefs.update_release = next((item["tag"] for item in UPDATE_RELEASES
                                     if addon_updater.version_key(item["version"]) >= current), "NONE")


def _beta_updates_changed(_self, _context):
    if PREFERENCES_LOADING:
        return
    _stop_addon_update()
    _set_update_releases([])
    UPDATE_STATUS.clear()
    UPDATE_STATUS["state"] = "idle"
    _save_preference_settings()
    _redraw_update_preferences()


def _redraw_update_preferences():
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == "PREFERENCES":
                area.tag_redraw()


def _poll_addon_update():
    global UPDATE_JOB, UPDATE_STATUS
    job = UPDATE_JOB
    if job is None:
        return None
    try:
        if not getattr(bpy.app, "online_access", False):
            raise addon_updater.UpdateError("offline")
        result = job.poll()
        if result["state"] == "releases":
            _set_update_releases(result["releases"])
            result = {"state": "available" if UPDATE_RELEASES else "empty"}
        if result["state"] == "ready":
            selected = job.release
            if (not selected or result.get("tag") != selected["tag"] or result["version"] != selected["version"]
                    or job.current_version != ADDON_VERSION or (selected["prerelease"] and not _accept_beta_updates())):
                raise addon_updater.UpdateError("selection_changed")
            if addon_reloader.is_busy(sys.modules[__name__]):
                UPDATE_STATUS = {"state": "waiting"}
                _redraw_update_preferences()
                return 0.25
            backup = addon_updater.install_release(
                job.directory / "release.zip", Path(__file__).parent,
                result["version"], bpy.app.version,
                protected_paths=(_settings_path(), _snippets_path()), current_version=ADDON_VERSION,
                allow_downgrade=addon_updater.version_key(selected["version"]) < addon_updater.version_key(ADDON_VERSION))
            result = {"state": "reloading", "version": result["version"], "backup": str(backup)}
            try:
                addon_reloader.schedule(ADDON_ID, backup, result["version"])
            except Exception:
                result["state"] = "installed"
                print("Node Console: could not schedule activation; restart required")
        UPDATE_STATUS = result
    except addon_updater.UpdateError as exc:
        UPDATE_STATUS = {"state": "error", "code": exc.code}
        print(f"Node Console update: {exc}")
    except PermissionError as exc:
        UPDATE_STATUS = {"state": "error", "code": "permission_error"}
        print(f"Node Console update: {exc}")
    except Exception as exc:
        UPDATE_STATUS = {"state": "error", "code": "install_error"}
        print(f"Node Console update: {exc}")
    if UPDATE_STATUS["state"] in {"checking", "downloading"}:
        _redraw_update_preferences()
        return 0.25
    UPDATE_JOB = None
    job.close()
    _redraw_update_preferences()
    return None


def _stop_addon_update():
    global UPDATE_JOB, UPDATE_STATUS
    if bpy.app.timers.is_registered(_poll_addon_update):
        bpy.app.timers.unregister(_poll_addon_update)
    if UPDATE_JOB is not None:
        UPDATE_JOB.close()
        UPDATE_JOB = None
        UPDATE_STATUS = {"state": "idle"}


class NODECONSOLE_OT_UpdateAddon(Operator):
    bl_idname = "node_console.update_addon"
    bl_label = "Check for Updates"
    bl_description = "Read available GitHub releases without installing anything"
    bl_options = {"INTERNAL"}

    @classmethod
    def poll(cls, _context):
        return UPDATE_JOB is None and UPDATE_STATUS.get("state") not in {"installed", "reloading", "waiting_reload"}

    def execute(self, _context):
        global UPDATE_JOB, UPDATE_STATUS
        try:
            if not getattr(bpy.app, "online_access", False):
                raise addon_updater.UpdateError("offline")
            _set_update_releases([])
            UPDATE_JOB = addon_updater.UpdateJob(ADDON_VERSION, allow_beta=_accept_beta_updates())
            UPDATE_STATUS = {"state": "checking"}
            bpy.app.timers.register(_poll_addon_update, first_interval=0.25, persistent=True)
        except Exception as exc:
            _stop_addon_update()
            UPDATE_STATUS = {"state": "error", "code": getattr(exc, "code", "install_error")}
            self.report({"WARNING"}, _update_status_text())
            return {"CANCELLED"}
        _redraw_update_preferences()
        return {"FINISHED"}


class NODECONSOLE_OT_InstallRelease(Operator):
    bl_idname = "node_console.install_release"
    bl_label = "Install Selected Version"
    bl_description = "Confirm the selected release before downloading and replacing the add-on"
    bl_options = {"INTERNAL"}

    @classmethod
    def poll(cls, _context):
        selected = _selected_update_release()
        return (NODECONSOLE_OT_UpdateAddon.poll(_context) and selected is not None
                and selected["version"] != ADDON_VERSION)

    def invoke(self, context, _event):
        selected = _selected_update_release()
        if selected is None or selected["version"] == ADDON_VERSION:
            return {"CANCELLED"}
        try:
            addon_updater.validate_target(Path(__file__).parent)
        except addon_updater.UpdateError as exc:
            self.report({"WARNING"}, _ui_text("Cannot update a source checkout; install the release ZIP first")
                        if exc.code == "development_install" else _ui_text("Installation path is not safe to replace"))
            return {"CANCELLED"}
        self._confirmed_release = dict(selected)
        self._confirmed_current = ADDON_VERSION
        return context.window_manager.invoke_props_dialog(self, width=380,
                    title=_ui_text("Install Selected Version"), confirm_text=_ui_text("Install"))

    def draw(self, _context):
        selected = self._confirmed_release
        column = self.layout.column(align=True)
        column.label(text=f"{ADDON_VERSION}  >  {_release_label(selected)}")
        if selected["prerelease"]:
            row = column.row()
            row.alert = True
            row.label(text=_ui_text("Beta versions may be unstable"), icon="ERROR")
        if addon_updater.version_key(selected["version"]) < addon_updater.version_key(ADDON_VERSION):
            row = column.row()
            row.alert = True
            row.label(text=_ui_text("This will install an older version"), icon="ERROR")
            column.label(text=_ui_text("Older versions may restore the old update interface"))
        column.label(text=_ui_text("A local backup will be kept"))

    def execute(self, _context):
        global UPDATE_JOB, UPDATE_STATUS
        selected = getattr(self, "_confirmed_release", None)
        if (selected is None or selected != _selected_update_release()
                or getattr(self, "_confirmed_current", None) != ADDON_VERSION
                or not self.poll(_context)):
            self.report({"WARNING"}, _ui_text("Selection changed; confirm the version again"))
            return {"CANCELLED"}
        try:
            if not getattr(bpy.app, "online_access", False):
                raise addon_updater.UpdateError("offline")
            addon_updater.validate_target(Path(__file__).parent)
            UPDATE_JOB = addon_updater.UpdateJob(ADDON_VERSION, action="install",
                                                 allow_beta=_accept_beta_updates(), release=selected)
            UPDATE_STATUS = {"state": "checking"}
            bpy.app.timers.register(_poll_addon_update, first_interval=0.25, persistent=True)
        except Exception as exc:
            _stop_addon_update()
            UPDATE_STATUS = {"state": "error", "code": getattr(exc, "code", "install_error")}
            self.report({"WARNING"}, _update_status_text())
            return {"CANCELLED"}
        _redraw_update_preferences()
        return {"FINISHED"}


_ai_credentials = {}


def _ai_enabled_changed(prefs, context):
    if PREFERENCES_LOADING:
        return
    _update_settings({"ai_enabled": prefs.ai_enabled})
    if prefs.ai_enabled:
        prefs.ai_expanded = True
        return
    op = ACTIVE_CONSOLE_OPERATOR
    if op and op._assistant:
        if op._assistant.enabled:
            # Stop any pending request and restore the original node tree.
            op._finish(context, {"CANCELLED"})
        else:
            op._assistant.stop(context)
            op._assistant = None


def _get_ai_key(prefs):
    return _ai_credentials.get(ai_client.destination(prefs), "")


def _set_ai_key(prefs, key):
    destination = ai_client.destination(prefs)
    if key:
        _ai_credentials[destination] = key
    else:
        _ai_credentials.pop(destination, None)


def _ai_models_property(provider):
    return StringProperty(name="Models (comma-separated)", default=ai_client.MODEL_DEFAULTS[provider],
                          translation_context=ui_translations.CONTEXT)


class ENS_AddonPreferences(AddonPreferences):
    bl_idname = ADDON_ID

    ai_enabled: BoolProperty(
        name="Enable AI assistant (Beta)", default=False, update=_ai_enabled_changed,
        description="Show the AI button in Node Console. Independent of Beta updates",
        translation_context=ui_translations.CONTEXT,
    )
    ai_expanded: BoolProperty(name="AI", default=True, translation_context=ui_translations.CONTEXT)
    ai_provider: EnumProperty(name="Provider", translation_context=ui_translations.CONTEXT,
                              items=(("OPENAI", "OpenAI", ""), ("CLAUDE", "Claude", ""),
                                     ("DEEPSEEK", "DeepSeek", ""), ("CUSTOM", "Other", "")),
                              default="OPENAI")
    ai_endpoint: StringProperty(name="Chat Completions URL", default="",
                                translation_context=ui_translations.CONTEXT)
    ai_models: _ai_models_property("OPENAI")
    ai_claude_models: _ai_models_property("CLAUDE")
    ai_deepseek_models: _ai_models_property("DEEPSEEK")
    ai_custom_models: _ai_models_property("CUSTOM")
    ai_key: StringProperty(name="API key (session only)", subtype="PASSWORD", options={"SKIP_SAVE"},
                           get=_get_ai_key, set=_set_ai_key, translation_context=ui_translations.CONTEXT)

    search_language: EnumProperty(
        translation_context=ui_translations.CONTEXT,
        name="Node Language",
        description="Use English only, or search English and a second language using Blender's installed translations",
        items=NODE_LANGUAGE_ITEMS,
        default=_default_search_language(), update=_node_language_changed,
    )

    accept_beta_updates: BoolProperty(translation_context=ui_translations.CONTEXT, name="Accept Beta Versions",
        description="Include published prereleases when checking for updates; does not install automatically",
        default=False, update=_beta_updates_changed)
    update_release: EnumProperty(translation_context=ui_translations.CONTEXT, name="Available Versions", items=_update_release_items,
                                 update=_update_release_changed, options={"SKIP_SAVE"})

    display_mode: EnumProperty(
        translation_context=ui_translations.CONTEXT,
        name="Search Result Display",
        description="How node names are shown in the custom search panel",
        items=_display_mode_items,
        default=0 if _default_search_language() == "en_US" else 2,
        update=_preference_changed,
    )
    chinese_fuzzy_match: BoolProperty(
        translation_context=ui_translations.CONTEXT,
        name="Enable Chinese Fuzzy Match",
        description="Allow sparse Chinese/pinyin matching such as '设置法向' matching '设置曲线法向'. May make searching slightly slower.",
        default=False,
        update=_preference_changed,
    )
    shortcut_key: EnumProperty(
        translation_context=ui_translations.CONTEXT,
        name="Shortcut Key",
        description="Keyboard key used to open Node Console in the node editor",
        items=(
            ("A", "A", ""),
            ("F", "F", ""),
            ("SPACE", "Space", ""),
        ),
        default="A",
        update=_shortcut_changed,
    )
    shortcut_shift: BoolProperty(
        translation_context=ui_translations.CONTEXT,
        name="Shift",
        description="Require Shift for the Node Console shortcut",
        default=True,
        update=_shortcut_changed,
    )
    shortcut_ctrl: BoolProperty(
        translation_context=ui_translations.CONTEXT,
        name="Ctrl",
        description="Require Ctrl for the Node Console shortcut",
        default=False,
        update=_shortcut_changed,
    )
    shortcut_alt: BoolProperty(
        translation_context=ui_translations.CONTEXT,
        name="Alt",
        description="Require Alt for the Node Console shortcut",
        default=False,
        update=_shortcut_changed,
    )
    shortcut_oskey: BoolProperty(
        translation_context=ui_translations.CONTEXT,
        name="Command",
        description="Require Command for the Node Console shortcut on macOS",
        default=False,
        update=_shortcut_changed,
    )
    snippet_shortcut_key: EnumProperty(
        translation_context=ui_translations.CONTEXT,
        name="Snippet Shortcut Key",
        description="Keyboard key used to save selected nodes as a snippet node",
        items=(
            ("G", "G", ""),
            ("A", "A", ""),
            ("F", "F", ""),
            ("SPACE", "Space", ""),
        ),
        default="G",
        update=_shortcut_changed,
    )
    snippet_shortcut_shift: BoolProperty(
        translation_context=ui_translations.CONTEXT,
        name="Shift",
        description="Require Shift for the snippet node shortcut",
        default=True,
        update=_shortcut_changed,
    )
    snippet_shortcut_ctrl: BoolProperty(
        translation_context=ui_translations.CONTEXT,
        name="Ctrl",
        description="Require Ctrl for the snippet node shortcut",
        default=sys.platform != "darwin",
        update=_shortcut_changed,
    )
    snippet_shortcut_alt: BoolProperty(
        translation_context=ui_translations.CONTEXT,
        name="Alt",
        description="Require Alt for the snippet node shortcut",
        default=False,
        update=_shortcut_changed,
    )
    snippet_shortcut_oskey: BoolProperty(
        translation_context=ui_translations.CONTEXT,
        name="Command",
        description="Require Command for the snippet node shortcut on macOS",
        default=sys.platform == "darwin",
        update=_shortcut_changed,
    )
    snippet_library_path: StringProperty(
        translation_context=ui_translations.CONTEXT,
        name="Snippet Library File",
        description="External JSON file used to store snippet nodes",
        default="",
        subtype="FILE_PATH",
        update=_preference_changed,
    )
    snippet_nodes_expanded: BoolProperty(
        translation_context=ui_translations.CONTEXT,
        name="Snippet Nodes",
        description="Show saved snippet nodes in preferences",
        default=False,
        update=_preference_changed,
    )
    scan_asset_libraries: BoolProperty(
        translation_context=ui_translations.CONTEXT,
        name="Show Cached Asset Nodes",
        description="Show cached Asset Library node groups in search results. Refresh Asset Index updates the cache.",
        default=True,
        update=_preference_changed,
    )
    category_color_mode: EnumProperty(
        translation_context=ui_translations.CONTEXT,
        name="Category Color Display",
        description="How category colors are shown in Node Console search results",
        items=(
            ("LINE", "Color Line", "Show a slim category color line at the left edge"),
            ("BLOCK", "Color Block", "Show colored category backgrounds"),
            ("OFF", "Off", "Hide category color decorations"),
        ),
        default="LINE",
        update=_visual_preference_changed,
    )
    ui_scale: FloatProperty(
        translation_context=ui_translations.CONTEXT,
        name="Console Size",
        description="Adjust the Node Console text and panel size",
        default=0.8 if sys.platform == "win32" else 1.0,
        min=0.5,
        max=2.0,
        soft_min=0.5,
        soft_max=2.0,
        step=10,
        update=_visual_preference_changed,
    )
    console_width: FloatProperty(
        translation_context=ui_translations.CONTEXT,
        name="Console Width",
        description="Adjust the Node Console panel width",
        default=float(PANEL_WIDTH),
        min=float(PANEL_MIN_WIDTH),
        max=float(PANEL_MAX_WIDTH),
        soft_min=float(PANEL_MIN_WIDTH),
        soft_max=float(PANEL_MAX_WIDTH),
        step=10,
        precision=0,
        update=_visual_preference_changed,
    )
    favorites_json: StringProperty(
        translation_context=ui_translations.CONTEXT,
        name="Favorite Nodes",
        description="Internal favorite node storage",
        default="[]",
        options={"HIDDEN"},
    )
    favorite_meta_json: StringProperty(
        translation_context=ui_translations.CONTEXT,
        name="Favorite Node Names",
        description="Internal favorite node display names",
        default="{}",
        options={"HIDDEN"},
    )

    def draw(self, _context):
        layout = self.layout

        settings_box = layout.box()
        _draw_update_header(settings_box, _context)
        private_links = settings_box.split(factor=0.5, align=False)
        private_left = private_links.column(align=True)
        private_right = private_links.column(align=True)

        def subdued_url_button(layout, prefix, title, url="", enabled=True, prefix_width=8):
            button_row = layout.row(align=True)
            button_row.enabled = enabled
            text = f"{prefix:<{prefix_width}}{title}"
            op = button_row.operator("wm.url_open", text=f"{text:<34}", icon="URL", translate=False)
            op.url = url

        bilibili, xiaohongshu, feishu, technical_dictionary = _social_link_labels()
        prefix_width = max(8, len(bilibili) + 1, len(xiaohongshu) + 1)
        subdued_url_button(private_left, bilibili, "周圣宇_Anthem", "https://space.bilibili.com/25142156?spm_id_from=333.1007.0.0", prefix_width=prefix_width)
        subdued_url_button(private_left, xiaohongshu, "一周不剩", "https://xhslink.com/m/6zzQ97wiPAI", prefix_width=prefix_width)

        subdued_url_button(private_right, feishu, technical_dictionary, "https://dcnztj4835bh.feishu.cn/wiki/ClI2wK0nyi2DvckJA5wcbmf7nBe?from=from_copylink")
        subdued_url_button(private_right, "GitHub:", f"Node Console v{ADDON_VERSION}", "https://github.com/AnthemZhou")

        settings_box.separator(type="LINE")

        display_top = settings_box.split(factor=0.5, align=False)
        display_left = display_top.box().column(align=True)
        display_right = display_top.box().column(align=True)

        language_row = display_left.split(factor=0.56, align=True)
        language_row.label(text=_ui_text("Node Language"))
        language_row.prop(self, "search_language", text="", translate=False)
        display_row = display_left.split(factor=0.56, align=True)
        display_row.enabled = getattr(self, "search_language", "zh_HANS") != "en_US"
        display_row.label(text=_ui_text("Search Result Display"))
        display_row.prop(self, "display_mode", text="", translate=False)
        category_row = display_left.split(factor=0.56, align=True)
        category_row.label(text=_ui_text("Category Color Display"))
        category_row.prop(self, "category_color_mode", text="")

        size_row = display_right.split(factor=0.56, align=True)
        size_row.label(text=_ui_text("Console Size"))
        size_controls = size_row.row(align=True)
        size_controls.prop(self, "ui_scale", text="", slider=True)
        size_controls.operator(NODECONSOLE_OT_ResetConsoleSize.bl_idname, icon="FILE_REFRESH", text="")
        width_row = display_right.split(factor=0.56, align=True)
        width_row.label(text=_ui_text("Console Width"))
        width_controls = width_row.row(align=True)
        width_controls.prop(self, "console_width", text="")
        width_controls.operator(NODECONSOLE_OT_ResetConsoleWidth.bl_idname, icon="FILE_REFRESH", text="")

        settings_box.separator(type="LINE")
        asset_top = settings_box.split(factor=0.5, align=False)
        asset_left = asset_top.box().row(align=True)
        asset_left.prop(self, "scan_asset_libraries", text=_ui_text("Show Cached Asset Nodes"))
        asset_right = asset_top.box().split(factor=0.56, align=True)
        asset_count = len(_asset_snapshot(SETTINGS_STORE.refresh(_settings_path())))
        asset_right.label(text=f"{_ui_text('Cached Assets')}: {asset_count}")
        refresh_controls = asset_right.row(align=True)
        refresh_controls.operator(NODECONSOLE_OT_RefreshAssetIndex.bl_idname, text=_ui_text("Refresh Asset Index"))
        refresh_controls.operator(NODECONSOLE_OT_RefreshAssetIndex.bl_idname, icon="FILE_REFRESH", text="")

        # Chinese fuzzy match is intentionally hidden during the 0.9.x pinyin
        # search rewrite. The property remains registered for compatibility.
        # settings_box.separator(type="LINE")
        # fuzzy_top = settings_box.split(factor=0.667, align=False)
        # fuzzy_left_middle = fuzzy_top.split(factor=0.5, align=False)
        # fuzzy_left_middle.prop(self, "chinese_fuzzy_match", text=_ui_text("Enable Chinese Fuzzy Match"))
        # fuzzy_left_middle.label(text=_ui_text("May slightly slow live search"))
        # fuzzy_top.label(text="")

        box = layout.box()
        box.label(text=_ui_text("Open Search Shortcut"))
        row = box.row(align=False)
        row.prop(self, "shortcut_key", text="", translate=False)
        row.separator(factor=1.0)
        if sys.platform == "darwin":
            row.prop(self, "shortcut_oskey", text=_ui_text("Command"), toggle=True, translate=False)
            row.separator(factor=0.45)
        row.prop(self, "shortcut_ctrl", text="Ctrl", toggle=True, translate=False)
        row.separator(factor=0.45)
        row.prop(self, "shortcut_shift", text="Shift", toggle=True, translate=False)
        row.separator(factor=0.45)
        row.prop(self, "shortcut_alt", text="Alt", toggle=True, translate=False)
        box.separator(type="LINE")
        box.label(text=_ui_text("Save Snippet Node Shortcut"))
        row = box.row(align=False)
        row.prop(self, "snippet_shortcut_key", text="", translate=False)
        row.separator(factor=1.0)
        if sys.platform == "darwin":
            row.prop(self, "snippet_shortcut_oskey", text=_ui_text("Command"), toggle=True, translate=False)
            row.separator(factor=0.45)
        row.prop(self, "snippet_shortcut_ctrl", text="Ctrl", toggle=True, translate=False)
        row.separator(factor=0.45)
        row.prop(self, "snippet_shortcut_shift", text="Shift", toggle=True, translate=False)
        row.separator(factor=0.45)
        row.prop(self, "snippet_shortcut_alt", text="Alt", toggle=True, translate=False)
        conflict_labels = _shortcut_conflict_labels()
        if conflict_labels:
            warning = box.box()
            warning.label(text=f"{_ui_text('Shortcut conflict')}:")
            warning.label(text=_ui_text("Current shortcut temporarily overrides"))
            for label in conflict_labels[:3]:
                conflict_row = warning.row()
                conflict_row.alert = True
                conflict_row.label(text=label)
            if len(conflict_labels) > 3:
                conflict_row = warning.row()
                conflict_row.alert = True
                conflict_row.label(text=f"+ {len(conflict_labels) - 3}")
            warning.label(text=_ui_text("Original shortcut restores after Node Console uses a non-conflicting shortcut."))

        favorite_meta = _load_favorite_meta()
        favorite_tree_meta = _load_identifier_tree_meta("favorite_tree_meta")
        shortcut_tree_meta = _load_identifier_tree_meta("shortcut_tree_meta")
        lists = layout.split(factor=0.5, align=False)

        favorites = _load_favorites()
        left_col = lists.column()
        box = left_col.box()
        box.label(text=_ui_text("Favorites"))
        if not favorites:
            box.label(text=_ui_text("No favorite nodes"))
        else:
            grouped_favorites = _group_identifiers_by_tree(
                sorted(favorites, key=lambda item: _entry_display_label(item, favorite_meta.get(item, item)).lower()),
                favorite_tree_meta,
            )
            for tree_id, label in NODE_TREE_GROUPS:
                identifiers = grouped_favorites.get(tree_id, [])
                if not identifiers:
                    continue
                if tree_id != next((item[0] for item in NODE_TREE_GROUPS if grouped_favorites.get(item[0])), None):
                    box.separator(type="LINE")
                header = box.row()
                header.enabled = False
                header.label(text=_ui_text(label))
                for identifier in identifiers:
                    row = box.row(align=True)
                    row.label(text=_entry_display_label(identifier, favorite_meta.get(identifier, identifier)))
                    remove_op = row.operator(NODECONSOLE_OT_RemoveFavorite.bl_idname, text="", icon="X")
                    remove_op.identifier = identifier
                    remove_op.tree_id = tree_id

        shortcuts = _load_shortcuts()
        right_col = lists.column()
        box = right_col.box()
        box.label(text=_ui_text("Shortcuts"))
        if not shortcuts:
            box.label(text=_ui_text("No node shortcuts"))
        else:
            grouped_shortcuts = _group_identifiers_by_tree(shortcuts, shortcut_tree_meta)
            for tree_id in _valid_node_tree_ids():
                grouped_shortcuts[tree_id] = _load_shortcuts_for_tree(tree_id)
            for tree_id, label in NODE_TREE_GROUPS:
                identifiers = grouped_shortcuts.get(tree_id, [])
                if not identifiers:
                    continue
                if tree_id != next((item[0] for item in NODE_TREE_GROUPS if grouped_shortcuts.get(item[0])), None):
                    box.separator(type="LINE")
                header = box.row()
                header.enabled = False
                header.label(text=_ui_text(label))
                for identifier in identifiers:
                    row = box.row(align=True)
                    row.label(text=_entry_display_label(identifier, favorite_meta.get(identifier, identifier)))
                    up_op = row.operator(NODECONSOLE_OT_MoveShortcut.bl_idname, text="", icon="TRIA_UP")
                    up_op.identifier = identifier
                    up_op.direction = "UP"
                    up_op.tree_id = tree_id
                    down_op = row.operator(NODECONSOLE_OT_MoveShortcut.bl_idname, text="", icon="TRIA_DOWN")
                    down_op.identifier = identifier
                    down_op.direction = "DOWN"
                    down_op.tree_id = tree_id
                    remove_op = row.operator(NODECONSOLE_OT_RemoveShortcut.bl_idname, text="", icon="X")
                    remove_op.identifier = identifier
                    remove_op.tree_id = tree_id

        snippets_box = layout.box()
        header = snippets_box.row(align=True)
        header.prop(self, "snippet_nodes_expanded", text="", icon="TRIA_DOWN" if self.snippet_nodes_expanded else "TRIA_RIGHT", emboss=False)
        header.label(text=_ui_text("Snippet Nodes"))
        if self.snippet_nodes_expanded:
            snippets = sorted(_snippet_search_snapshot()["snippets"], key=lambda item: (str(item.get("tree_type", "")), str(item.get("category", "")), str(item.get("name", "")).lower()))
            if not snippets:
                snippets_box.label(text=_ui_text("No snippet nodes"))
            else:
                first_rendered = True
                for tree_id, label in NODE_TREE_GROUPS:
                    group = [item for item in snippets if item.get("tree_type") == tree_id]
                    if not group:
                        continue
                    if not first_rendered:
                        snippets_box.separator(type="LINE")
                    first_rendered = False
                    header = snippets_box.row()
                    header.enabled = False
                    header.label(text=_ui_text(label))
                    for snippet in group:
                        node_count = snippet["node_count"]
                        link_count = snippet["link_count"]
                        row = snippets_box.row(align=True)
                        row.label(text=f"{_snippet_category_label(snippet.get('category', 'NONE'))} > {snippet.get('name', '')}  ({node_count} {_ui_text('nodes')} / {link_count} {_ui_text('links')})")
                        remove_op = row.operator(NODECONSOLE_OT_RemoveSnippet.bl_idname, text="", icon="X")
                        remove_op.snippet_id = str(snippet.get("id", ""))

        library_box = layout.box()
        library_header = library_box.row(align=True)
        library_header.label(text=_ui_text("Snippet Libraries"), icon="TRIA_DOWN")
        library_list = library_box.box()
        library_row = library_list.row(align=True)
        library_row.label(text=_ui_text("Default Library"))
        library_row.label(text=_ui_text("Active"), icon="CHECKMARK")
        library_path_row = library_list.row(align=True)
        library_path_row.enabled = False
        library_path_row.label(text=str(_snippets_path()))
        library_box.prop(self, "snippet_library_path", text=_ui_text("Snippet Library File"))

        ai_box = layout.box()
        ai_header = ai_box.row(align=True)
        ai_header.prop(self, "ai_enabled")
        if self.ai_enabled:
            ai_header.prop(self, "ai_expanded", text="", icon="TRIA_DOWN" if self.ai_expanded else "TRIA_RIGHT", emboss=False)
        if self.ai_enabled and self.ai_expanded:
            ai_box.prop(self, "ai_provider")
            if self.ai_provider == "CUSTOM":
                ai_box.prop(self, "ai_endpoint")
            ai_box.prop(self, ai_client.MODEL_FIELDS[self.ai_provider])
            key_row = ai_box.row()
            key_row.enabled = self.ai_provider != "CUSTOM" or bool(self.ai_endpoint.strip())
            key_row.prop(self, "ai_key")
            ai_box.label(text=_ui_text("Send shares your prompt and referenced node data with this endpoint."), icon="INFO")


classes = (
    ENS_AddNodeByEnglishSearch,
    NODECONSOLE_OT_RefreshAssetIndex,
    NODECONSOLE_OT_ResetConsoleWidth,
    NODECONSOLE_OT_ResetConsoleSize,
    NODECONSOLE_OT_SaveSnippet,
    NODECONSOLE_OT_RemoveSnippet,
    NODECONSOLE_OT_RemoveFavorite,
    NODECONSOLE_OT_RemoveShortcut,
    NODECONSOLE_OT_MoveShortcut,
    NODECONSOLE_OT_UpdateAddon,
    NODECONSOLE_OT_InstallRelease,
    ENS_AddonPreferences,
)


def refresh_keymap():
    unregister_keymap()
    register_keymap()
    _update_keyconfigs()


def _retry_register_keymap():
    register_keymap()
    _update_keyconfigs()
    return None


def _refresh_keymap_from_timer():
    global KEYMAP_REFRESH_PENDING
    KEYMAP_REFRESH_PENDING = False
    refresh_keymap()
    return None


def _schedule_keymap_refresh():
    global KEYMAP_REFRESH_PENDING
    if KEYMAP_REFRESH_PENDING:
        return
    KEYMAP_REFRESH_PENDING = True
    try:
        bpy.app.timers.register(_refresh_keymap_from_timer, first_interval=0.05)
    except Exception:
        KEYMAP_REFRESH_PENDING = False
        refresh_keymap()


def _update_keyconfigs():
    try:
        bpy.context.window_manager.keyconfigs.update()
    except Exception:
        pass


def _node_console_keymaps(keyconfig):
    if not keyconfig:
        return
    for keymap in keyconfig.keymaps:
        yield keymap


def _node_console_keymap_idnames() -> set[str]:
    return {ENS_AddNodeByEnglishSearch.bl_idname, NODECONSOLE_OT_SaveSnippet.bl_idname, *NODE_CONSOLE_LEGACY_KEYMAP_IDNAMES}


def _node_console_search_keymap_definition(prefs=None) -> dict:
    return {
        "keymap": NODE_CONSOLE_KEYMAP_NAME,
        "space_type": NODE_CONSOLE_KEYMAP_SPACE_TYPE,
        "idname": ENS_AddNodeByEnglishSearch.bl_idname,
        "type": prefs.shortcut_key if prefs else "A",
        "value": "PRESS",
        "shift": prefs.shortcut_shift if prefs else True,
        "ctrl": prefs.shortcut_ctrl if prefs else False,
        "alt": prefs.shortcut_alt if prefs else False,
        "oskey": prefs.shortcut_oskey if prefs else False,
    }


def _node_console_save_snippet_keymap_definition(prefs=None) -> dict:
    return {
        "keymap": NODE_CONSOLE_KEYMAP_NAME,
        "space_type": NODE_CONSOLE_KEYMAP_SPACE_TYPE,
        "idname": NODECONSOLE_OT_SaveSnippet.bl_idname,
        "type": prefs.snippet_shortcut_key if prefs else "G",
        "value": "PRESS",
        "shift": prefs.snippet_shortcut_shift if prefs else True,
        "ctrl": prefs.snippet_shortcut_ctrl if prefs else sys.platform != "darwin",
        "alt": prefs.snippet_shortcut_alt if prefs else False,
        "oskey": prefs.snippet_shortcut_oskey if prefs else sys.platform == "darwin",
    }


def _node_console_keymap_definitions(prefs=None) -> tuple[dict, ...]:
    return (_node_console_search_keymap_definition(prefs), _node_console_save_snippet_keymap_definition(prefs))


def _register_node_console_keymap_item(keyconfig, definition: dict):
    if not keyconfig:
        return None

    keymap_name = definition.get("keymap", NODE_CONSOLE_KEYMAP_NAME)
    space_type = definition.get("space_type", NODE_CONSOLE_KEYMAP_SPACE_TYPE)
    keymap = keyconfig.keymaps.get(keymap_name)
    if not keymap:
        keymap = keyconfig.keymaps.new(name=keymap_name, space_type=space_type)

    keymap_args = {
        "type": definition.get("type", "A"),
        "value": definition.get("value", "PRESS"),
        "shift": definition.get("shift", False),
        "ctrl": definition.get("ctrl", False),
        "alt": definition.get("alt", False),
        "oskey": definition.get("oskey", False),
    }
    idname = definition.get("idname", ENS_AddNodeByEnglishSearch.bl_idname)
    try:
        keymap_item = keymap.keymap_items.new(idname, head=True, **keymap_args)
    except TypeError:
        keymap_item = keymap.keymap_items.new(idname, **keymap_args)
    return keymap, keymap_item


def _node_editor_keymaps(keyconfig):
    if not keyconfig:
        return
    for keymap_name in ("Node Editor", "Node Generic"):
        keymap = keyconfig.keymaps.get(keymap_name)
        if keymap:
            yield keymap


def _shortcut_text(key_type: str, shift: bool, ctrl: bool, alt: bool, oskey: bool) -> str:
    parts = []
    if oskey:
        parts.append("Command")
    if ctrl:
        parts.append("Ctrl")
    if shift:
        parts.append("Shift")
    if alt:
        parts.append("Alt")
    parts.append(key_type.title() if len(key_type) > 1 else key_type)
    return " + ".join(parts)


def _keymap_item_label(item) -> str:
    name = getattr(item, "name", "") or getattr(item, "idname", "")
    return str(name) if name else "Unknown"


def _keymap_item_matches_shortcut(item, key_type: str, shift: bool, ctrl: bool, alt: bool, oskey: bool) -> bool:
    return (
        item.idname not in _node_console_keymap_idnames()
        and item.type == key_type
        and item.value == "PRESS"
        and bool(item.shift) == bool(shift)
        and bool(item.ctrl) == bool(ctrl)
        and bool(item.alt) == bool(alt)
        and bool(item.oskey) == bool(oskey)
        and bool(getattr(item, "active", True))
    )


def _shortcut_conflict_labels() -> list[str]:
    prefs = _preferences()
    if not prefs:
        return []

    key_type = prefs.shortcut_key
    shift = prefs.shortcut_shift
    ctrl = prefs.shortcut_ctrl
    alt = prefs.shortcut_alt
    oskey = prefs.shortcut_oskey
    if key_type == "A" and shift and not ctrl and not alt and not oskey:
        return []
    shortcut = _shortcut_text(key_type, shift, ctrl, alt, oskey)
    labels = []
    seen = set()
    keyconfigs = bpy.context.window_manager.keyconfigs
    for keyconfig in (keyconfigs.user, keyconfigs.addon, keyconfigs.default):
        for keymap in _node_editor_keymaps(keyconfig):
            for item in keymap.keymap_items:
                if not _keymap_item_matches_shortcut(item, key_type, shift, ctrl, alt, oskey):
                    continue
                label = f"{_keymap_item_label(item)} ({shortcut})"
                if label in seen:
                    continue
                seen.add(label)
                labels.append(label)
    return labels


def _cleanup_user_keymap_overrides():
    removed = 0
    user_keyconfig = bpy.context.window_manager.keyconfigs.user
    for keymap in _node_console_keymaps(user_keyconfig):
        stale_items = [
            item
            for item in keymap.keymap_items
            if item.idname in _node_console_keymap_idnames()
        ]
        for item in stale_items:
            try:
                keymap.keymap_items.remove(item)
                removed += 1
            except Exception:
                pass
    return removed


def _remove_node_console_keymap_items():
    removed = 0
    keyconfig = bpy.context.window_manager.keyconfigs.addon
    for keymap in _node_console_keymaps(keyconfig):
        stale_items = [item for item in keymap.keymap_items if item.idname in _node_console_keymap_idnames()]
        for item in stale_items:
            try:
                keymap.keymap_items.remove(item)
                removed += 1
            except Exception:
                pass
    removed += _cleanup_user_keymap_overrides()
    _update_keyconfigs()
    return removed


def register_keymap():
    prefs = _preferences()

    keyconfig = bpy.context.window_manager.keyconfigs.addon
    if not keyconfig:
        try:
            bpy.app.timers.register(_retry_register_keymap, first_interval=0.5)
        except Exception:
            pass
        return

    _remove_node_console_keymap_items()

    for definition in _node_console_keymap_definitions(prefs):
        registered = _register_node_console_keymap_item(keyconfig, definition)
        if registered:
            KEYMAP_ITEMS.append(registered)
    _update_keyconfigs()


def unregister_keymap():
    while KEYMAP_ITEMS:
        keymap, keymap_item = KEYMAP_ITEMS.pop()
        try:
            keymap.keymap_items.remove(keymap_item)
        except Exception:
            pass
    _remove_node_console_keymap_items()
    _update_keyconfigs()


def register():
    global IME_UNINSTALL
    try:
        bpy.app.translations.unregister(ADDON_ID)
    except Exception:
        pass
    bpy.app.translations.register(ADDON_ID, TRANSLATIONS)
    try:
        from .ime_input import install_if_available
        if IME_UNINSTALL is None:
            IME_UNINSTALL = install_if_available(sys.modules[__name__])
        for cls in classes:
            if issubclass(cls, Operator):
                cls.bl_translation_context = ui_translations.CONTEXT
            bpy.utils.register_class(cls)
        _load_preferences_from_settings()
        _set_update_releases([])
        register_keymap()
        if not bpy.app.background and not bpy.app.timers.is_registered(_warm_search_font):
            bpy.app.timers.register(_warm_search_font, first_interval=0.5)
    except Exception:
        unregister()
        raise


def unregister():
    global BACKGROUND_ASSET_INDEX, KEYMAP_REFRESH_PENDING, ACTIVE_SNIPPET_DIALOG, IME_UNINSTALL
    ai_console._conversations.clear()
    _ai_credentials.clear()
    addon_reloader.cancel()
    _stop_addon_update()
    if IME_UNINSTALL is not None:
        uninstall_ime = IME_UNINSTALL
        IME_UNINSTALL = None
        uninstall_ime(bpy.context)
    SETTINGS_STORE.clear()
    SNIPPETS_STORE.clear()
    SNIPPET_SEARCH_CACHE.clear()
    for callback in (_background_asset_index_step, _retry_register_keymap, _refresh_keymap_from_timer,
                     _warm_search_font):
        if bpy.app.timers.is_registered(callback):
            bpy.app.timers.unregister(callback)
    BACKGROUND_ASSET_INDEX = None
    KEYMAP_REFRESH_PENDING = False
    ACTIVE_SNIPPET_DIALOG = None
    _clear_search_caches()
    if ACTIVE_CONSOLE_OPERATOR is not None:
        ACTIVE_CONSOLE_OPERATOR._finish(bpy.context, {"CANCELLED"})
    unregister_keymap()

    for cls in reversed(classes):
        if cls.is_registered:
            bpy.utils.unregister_class(cls)
    try:
        bpy.app.translations.unregister(ADDON_ID)
    except Exception:
        pass
