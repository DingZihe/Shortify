from shortify.select.topic import apply, best_match, relevance, terms
from shortify.select.types import Window


def test_terms_keep_latin_words_and_cjk_phrases():
    found = terms("Why teams drop microservices 微服务架构")
    assert "why" in found
    assert "microservices" in found
    assert "微服务架构" in found
    assert "微服" in found and "服务" in found and "架构" in found


def test_terms_drop_stopwords_and_short_words():
    found = terms("the of a to 我们 然后 架构")
    assert "the" not in found
    assert "我们" not in found
    assert "然后" not in found
    assert "架构" in found


def test_terms_are_capped_and_unique():
    found = terms("一" * 40 + " microservices microservices")
    assert len(found) <= 12
    assert len(set(found)) == len(found)


def test_relevance_counts_distinct_terms():
    topic = terms("微服务架构")
    assert relevance("我们聊了微服务和架构", topic) == 0.6
    assert relevance("完全无关的内容", topic) == 0.0
    assert relevance("微服务架构", topic) == 1.0


def test_relevance_without_terms_is_zero():
    assert relevance("anything", ()) == 0.0


def test_apply_raises_matching_windows_and_says_why():
    matching = Window(start=0, end=30, text="为什么放弃微服务架构", score=20.0)
    other = Window(start=40, end=70, text="办公室装修记录", score=50.0)
    apply([matching, other], "微服务架构")
    assert matching.score > 20.0
    assert any(reason.startswith("topic") for reason in matching.reasons)
    assert other.score == 50.0
    assert other.relevance == 0.0
    assert best_match([matching, other]) == matching.relevance


def test_the_boost_is_capped():
    window = Window(start=0, end=30, text="微服务架构", score=95.0)
    apply([window], "微服务架构")
    assert window.score == 100.0


def test_an_empty_topic_changes_nothing():
    window = Window(start=0, end=30, text="anything", score=40.0)
    assert apply([window], "  ") == ()
    assert window.score == 40.0
