"""Generic scope persistence and refusal of retired validation paths."""
import importlib.util
from pathlib import Path
import pytest
ROOT=Path(__file__).resolve().parents[1]

def test_write_plan_creates_the_directory_when_starting_from_nothing(tmp_path):
    """`write_plan` 在**交付目录还不存在**时也要能写 —— 从零起步必然遇到。

    实测现场（A6 隔离树）：`FileNotFoundError: /tmp/a6/serial/delivery/CH03/范围.json`，
    因为仓库内 `delivery/<章>/` 早被历次跑建好了，**空目录起步才是真场景**
    （新书 / 新机器 / 干净检出 / 整本并行的空交付目录）。
    现象还会一路冒泡成 worker 整体崩溃：`run_chapter` 死在"每跑完一节就重建这一页"，
    看起来像"整章跑不动"，真因埋在最底下。
    """
    import importlib.util
    spec = importlib.util.spec_from_file_location("scopes_under_test", ROOT / "lib" / "scopes.py")
    scopes = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(scopes)

    fresh = tmp_path / "delivery" / "整本" / "CH03"          # 三层、全都不存在
    assert not fresh.exists()
    scope, added = scopes.sync_plan(fresh, ["CH03-S01", "CH03-S02"])
    assert scope == ["CH03-S01", "CH03-S02"]
    assert added == ["CH03-S01", "CH03-S02"]
    assert (fresh / scopes.PLAN_NAME).is_file(), "范围.json 没写出来"
    assert scopes._read_plan(fresh) == ["CH03-S01", "CH03-S02"], "写出来的内容读不回来"
    # 再写一次：幂等，且仍然只长大
    scope2, added2 = scopes.sync_plan(fresh, ["CH03-S03"])
    assert scope2 == ["CH03-S01", "CH03-S02", "CH03-S03"] and added2 == ["CH03-S03"]


def test_historical_validator_cannot_supply_delivery_approval():
    from aiforstudy.pipeline.stage_io import _legacy
    from aiforstudy.errors import ContractError
    with pytest.raises(ContractError,match='retired|退役'):
        _legacy('validate')
    assert not (ROOT/'lib/style_rules.py').exists()
