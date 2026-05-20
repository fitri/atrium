from atrium.services.token_counter import TokenCounter


class TestTokenCounter:
    def test_count_fallback(self):
        counter = TokenCounter()
        messages = [{"content": "hello world"}, {"content": "foo bar baz"}]
        count = counter.count(messages)
        assert count > 0
        assert count <= 20  # rough estimate

    def test_count_single_message(self):
        counter = TokenCounter()
        result = counter.count([{"content": "hello"}])
        assert result > 0

    def test_count_empty(self):
        counter = TokenCounter()
        result = counter.count([{"content": ""}])
        assert result == 3  # 0 words * 0.75 + 3 overhead
