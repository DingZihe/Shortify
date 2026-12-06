from shortify.select.picker import short_title
from shortify.select.scoring import score
from shortify.select.types import Segment, Window, words_in
from shortify.select.windows import build_windows


def test_density_counts_cjk_characters_as_words():
    assert words_in("hello world") == 2
    assert words_in("这是中文") == 4
    assert words_in("mixed 中文 text") == 4
    assert words_in("，。！") == 0


def test_a_chinese_window_is_not_sparse_speech():
    text = "今天我们来聊聊为什么很多团队的微服务拆分最后都失败了"
    result = score(text, 8.0)
    assert "dense speech" in result.reasons
    assert "sparse speech" not in result.reasons


def test_chinese_interrogatives_count_as_questions():
    asked = score("为什么你总是做错这件事", 5.0)
    stated = score("我今天做了这件事", 5.0)
    assert asked.value > stated.value
    assert any(reason.startswith("question") for reason in asked.reasons)


def test_the_fullwidth_question_mark_counts():
    asked = score("这样真的可以吗？", 4.0)
    stated = score("这样真的可以", 4.0)
    assert any(reason.startswith("question") for reason in asked.reasons)
    assert asked.value > stated.value


def test_chinese_numbers_and_percentages_count():
    result = score("把百分之三十的预算留给运维", 5.0)
    assert any(reason.startswith("numbers") for reason in result.reasons)


def test_chinese_filler_and_housekeeping_are_penalised():
    result = score("嗯嗯，那个那个，就是说，记得点赞关注订阅", 8.0)
    assert any(reason.startswith("filler") for reason in result.reasons)
    assert any(reason.startswith("housekeeping") for reason in result.reasons)
    assert result.value < 30


def test_cjk_windows_carry_a_word_count():
    segment = Segment(0.0, 5.0, "这是五个字")
    assert segment.words == 5
    windows = build_windows([segment], target=30, overlap=5)
    assert windows[0].words == 5


def test_a_chinese_title_needs_no_spaces():
    title = short_title("为什么很多团队的微服务拆分最后都失败了", at=10)
    assert title.startswith("为什么")
    assert len(title) <= 64


def test_a_long_chinese_title_is_cut_by_characters():
    text = "这是一个非常非常长的中文标题需要被截断否则在手机上会显示不下"
    title = short_title(text, at=0)
    assert title.endswith("…")
    assert len(title) <= 22


def test_a_chinese_sentence_ends_at_the_fullwidth_stop():
    title = short_title("第一句话讲完了。第二句话不该出现", at=0)
    assert title == "第一句话讲完了。"


def test_window_words_are_script_neutral():
    window = Window(start=0, end=4, text="你好 world")
    assert window.words == 3
