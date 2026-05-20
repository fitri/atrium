class TokenCounter:
    def __init__(self):
        try:
            import tiktoken
            self._encoding = tiktoken.encoding_for_model("gpt-4")
            self._has_encoder = True
        except ImportError:
            self._encoding = None
            self._has_encoder = False

    def count(self, messages: list[dict]) -> int:
        if self._has_encoder:
            total = 0
            for m in messages:
                total += len(self._encoding.encode(m.get("content", "")))
            total += len(messages) * 3
            return total
        return sum(int(len(m.get("content", "").split()) * 0.75) + 3 for m in messages)
