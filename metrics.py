"""增速/脉冲指标计算(基于历史快照)。纯函数,便于单测。"""


def compute_velocity_metrics(stars_now, history):
    """v30=(stars_t-stars_t-30)/30; a=v7/v30; pulse=stars_last3d/stars_last30d。

    缺失对应历史快照时返回 None(表示缺失,不用 0 伪造)。
    """
    history = history or {}
    s30 = history.get("s30")
    s7 = history.get("s7")
    s3 = history.get("s3")
    v30 = v7 = a = pulse = None
    if isinstance(s30, dict) and s30.get("stars") is not None:
        v30 = (stars_now - s30["stars"]) / 30.0
    if isinstance(s7, dict) and s7.get("stars") is not None:
        v7 = (stars_now - s7["stars"]) / 7.0
    if v30 is not None and v7 is not None and v30 > 0:
        a = v7 / v30
    if (isinstance(s30, dict) and s30.get("stars") is not None
            and isinstance(s3, dict) and s3.get("stars") is not None):
        stars_last30 = stars_now - s30["stars"]
        stars_last3 = stars_now - s3["stars"]
        if stars_last30 > 0:
            pulse = stars_last3 / stars_last30
    return {"v30": v30, "v7": v7, "a": a, "pulse": pulse}


def compute_growth_rate(current, previous):
    """增长率 (current - previous)/previous;缺失或 previous<=0 返回 None。"""
    if current is None or previous is None:
        return None
    try:
        cur = float(current)
        prev = float(previous)
    except (TypeError, ValueError):
        return None
    if prev <= 0:
        return None
    return (cur - prev) / prev
