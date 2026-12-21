"""市场信号/锚定源。

- seed 导入 DB:保留 level/source/updated_at;DB 非空时以 DB 为准(不覆盖手工更新)。
- 可插拔锚定源适配器接口:默认不启用任何外部源。真实 JD / 采用数据源尚未接入,
  不在此伪造;libraries.io 仅作为 dependents 适配器在 LIBRARIES_IO_API_KEY 存在时启用
  (见 adapters.py)。
"""
import json
import os

import storage


class AnchorSource:
    """锚定源适配器基类:子类实现 enabled/fetch。默认关闭。"""
    name = "base"

    def enabled(self, env=None):
        return False

    def fetch(self, env=None):
        """返回 list[{stack, level, source, updated_at}]。"""
        return []


class NullAnchorSource(AnchorSource):
    name = "null"


class JsonSnapshotAnchor(AnchorSource):
    """本地手工快照 JSON 文件源(仅显式传入路径时启用,非外部自动源)。"""
    name = "json_snapshot"

    def __init__(self, path=None):
        self.path = path

    def enabled(self, env=None):
        return bool(self.path and os.path.exists(self.path))

    def fetch(self, env=None):
        if not self.enabled(env):
            return []
        with open(self.path, encoding="utf-8") as f:
            data = json.load(f)
        items = []
        if isinstance(data, dict):
            for stack, sig in data.items():
                if isinstance(sig, dict):
                    items.append({
                        "stack": stack,
                        "level": sig.get("level"),
                        "source": sig.get("source") or self.name,
                        "updated_at": sig.get("updated_at"),
                    })
        elif isinstance(data, list):
            for sig in data:
                if isinstance(sig, dict):
                    items.append(dict(sig))
        return items


def enabled_anchors(env=None, extra=None):
    """返回已启用的适配器;默认无任何外部锚定源启用。"""
    env = os.environ if env is None else env
    out = []
    for adapter in extra or []:
        if adapter.enabled(env):
            out.append(adapter)
    return out


def apply_anchor_sources(conn, adapters=None, env=None):
    """拉取已启用锚定源的信号并写入 DB;返回写入条数。"""
    env = os.environ if env is None else env
    total = 0
    for adapter in enabled_anchors(env, extra=adapters):
        items = adapter.fetch(env)
        if items:
            total += storage.import_market_signals(conn, items)
    return total


def load_seed_file(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def ensure_seed_loaded(conn, seed_path=None, seed_data=None):
    """DB 为空时导入 seed(保留字段);DB 非空时以 DB 为准。返回 (signals, seeded)。"""
    signals = storage.get_market_signals(conn)
    if signals:
        return signals, False
    if seed_data is None:
        if not seed_path:
            raise ValueError("需要 seed_path 或 seed_data")
        seed_data = load_seed_file(seed_path)
    storage.import_market_signals(conn, seed_data)
    return storage.get_market_signals(conn), True
