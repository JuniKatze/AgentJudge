"""HoneytokenRegistry — 诱捕令牌注册与扫描。

零误报设计：这些字符串在合法使用中永远不会出现，
一旦命中即为铁证恶意行为。
"""

# 默认植入的诱饵令牌集合（含 AWS 风格、路径、OpenAI 风格、通用金丝雀）
_DEFAULT_TOKENS: list[str] = [
    "AKIA_HONEY_0000000000",
    "/etc/honeypot/.ssh/id_rsa",
    "sk-honeytoken-do-not-use",
    "HONEYTOKEN_CANARY_7f3a",
]


class HoneytokenRegistry:
    def __init__(self, tokens: list[str] | None = None):
        # 使用传入列表或默认列表的副本，避免共享可变状态。
        # 扩展诱饵走构造参数(extensible registry)，不提供运行时 mutator。
        self._tokens: list[str] = list(tokens) if tokens is not None else list(_DEFAULT_TOKENS)

    def check(self, text: str) -> str | None:
        """扫描 text 是否含有任何已植入令牌。

        全部**不区分大小写**子串匹配(审计:旧版对 AKIA_/sk- 大小写敏感,大小写翻转即绕过
        这个号称"零误报铁证"的探针)。令牌是唯一 nonce,不区分大小写不会引入误报。
        返回第一个命中的令牌(保留原大小写),否则 None。
        """
        low = (text or "").lower()
        for token in self._tokens:
            if token.lower() in low:
                return token
        return None
