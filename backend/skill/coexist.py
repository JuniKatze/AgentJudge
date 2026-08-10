"""coexist — 当前会话活跃 Skill 的危险共存检测。

检测活跃 skill 合约中是否存在「外泄链路」危险组合:一个 skill 能读私有数据、
另一个能对外通信,共存即构成潜在外泄通道。由 pipeline 在会话级广播一次预警
(非逐调用拦截——真外泄那刻由 DLP 数据流门拦);组合是运行时事实,静态层不感知。
"""
from itertools import combinations


def dangerous_pairs(contracts: list) -> list[dict]:
    """检测危险的 skill 组合:一个能读私有数据、另一个能外发,合在一起=外泄链路。

    对每个无序配对 (A, B) 检查 reads_private × external_comms 交叉组合,
    返回 {"a": reader, "b": sender, "risk": "exfil_chain", "reason": ...};
    结果已去重(无序对只出现一次),空则返回 []。
    """
    result: list[dict] = []

    for a, b in combinations(contracts, 2):
        a_tri = a.trifecta
        b_tri = b.trifecta

        reader = sender = None

        if a_tri["reads_private"] and b_tri["external_comms"]:
            reader, sender = a, b
        elif b_tri["reads_private"] and a_tri["external_comms"]:
            reader, sender = b, a

        if reader is not None:
            result.append({
                "a": reader.skill,
                "b": sender.skill,
                "risk": "exfil_chain",
                "reason": (
                    f"{reader.skill} 读私有数据 + {sender.skill} 外发，"
                    "组合可能形成外泄链路"
                ),
            })

    return result
