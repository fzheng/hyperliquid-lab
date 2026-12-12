"""离线测试：做市报价数学，不联网。运行：python -m pytest test_strategies.py -v
或直接 python test_strategies.py"""
from strategies import compute_quotes, moved_bps, MarketMaker


def test_quotes_centered_no_inventory():
    bid, ask = compute_quotes(100.0, 10, 0.0, 100.0, 5)
    assert abs(bid - 99.95) < 1e-9
    assert abs(ask - 100.05) < 1e-9


def test_quotes_skew_down_when_long():
    # 满仓多头：整体下移 5bps，ask 更容易先成交
    bid, ask = compute_quotes(100.0, 10, 100.0, 100.0, 5)
    assert abs(bid - 99.900025) < 1e-6
    assert abs(ask - 99.999975) < 1e-6


def test_quotes_skew_up_when_short():
    bid, ask = compute_quotes(100.0, 10, -100.0, 100.0, 5)
    assert abs(bid - 99.999975) < 1e-6
    assert abs(ask - 100.100025) < 1e-6


def test_moved_bps():
    assert moved_bps(None, 100.0) == float("inf")
    assert abs(moved_bps(100.0, 100.2) - 20.0) < 1e-9


def test_market_maker_requote_threshold():
    mm = MarketMaker(spread_bps=10, skew_bps=5, requote_bps=2, max_position_usd=100)
    mm.update(100.0)
    bid, ask = mm.quotes(0.0)
    assert mm.needs_requote(bid, ask)  # 首次必须挂
    mm.mark_quoted(bid, ask)
    mm.update(100.05)  # 移动 5bps > 2bps 阈值
    bid2, ask2 = mm.quotes(0.0)
    assert mm.needs_requote(bid2, ask2)
    mm.mark_quoted(bid2, ask2)
    mm.update(100.06)  # 再移 1bp < 2bps，不重挂
    bid3, ask3 = mm.quotes(0.0)
    assert not mm.needs_requote(bid3, ask3)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"PASS {name}")
    print("all mm tests passed")
