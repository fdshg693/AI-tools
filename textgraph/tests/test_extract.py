from __future__ import annotations

from textgraph.extract import ExtractedLink, _mask_code, extract_links


def _raws(text: str) -> list[str]:
    return [link.raw for link in extract_links(text)]


def test_mask_code_returns_empty_and_plain_text_unchanged() -> None:
    assert _mask_code("") == ""
    assert _mask_code("ab\r\ncd\n") == "ab\r\ncd\n"


def test_mask_code_blanks_the_whole_fence_except_newlines() -> None:
    text = "```py\r\na `b`\r\n\n```  \r\nz\n"
    assert _mask_code(text) == " " * 6 + "\n" + " " * 6 + "\n\n" + " " * 6 + "\nz\n"


def test_mask_code_closes_a_fence_on_the_line_right_after_the_opener() -> None:
    assert _mask_code("```\n```\nz") == "   \n   \nz"


def test_mask_code_opens_a_fence_right_after_a_closing_fence() -> None:
    text = "```\n```\n```\nx\n```\nz"
    assert _mask_code(text) == "   \n   \n   \n \n   \nz"


def test_mask_code_ignores_backticks_in_the_middle_of_a_fenced_line() -> None:
    text = "```\nx```\ny\n```\nz"
    assert _mask_code(text) == "   \n    \n \n   \nz"


def test_mask_code_hides_an_unclosed_fence_to_the_end() -> None:
    assert _mask_code("a\n```\nb\nc") == "a\n   \n \n "
    assert _mask_code("```") == "   "
    assert _mask_code("```\n") == "   \n"


def test_mask_code_allows_any_indent_before_a_fence() -> None:
    # In a list item a fence is indented by more than three spaces.
    assert _mask_code("   ```\nx") == " " * 6 + "\n "
    assert _mask_code("1. a\n\n    ```\n    x\n    ```\nz") == (
        "1. a\n\n" + " " * 7 + "\n" + " " * 5 + "\n" + " " * 7 + "\nz"
    )


def test_mask_code_blanks_only_the_span_and_its_delimiters() -> None:
    assert _mask_code("a `b` c `d` e") == "a     c     e"
    assert _mask_code("a``b`c``d") == "a" + " " * 7 + "d"
    assert _mask_code("`a``b`c") == " " * 6 + "c"


def test_mask_code_keeps_newlines_inside_a_span() -> None:
    assert _mask_code("x `a\nb` y") == "x   \n   y"


def test_mask_code_detects_a_fence_on_the_line_after_a_span() -> None:
    assert _mask_code("`a`\n```\nx") == "   \n   \n "


def test_mask_code_does_not_open_a_fence_right_after_a_span() -> None:
    assert _mask_code("`a` ```\nx") == "    ```\nx"


def test_mask_code_opens_a_fence_before_a_span_can_close() -> None:
    # A fence ends the paragraph, so the `` in front of it stays literal.
    assert _mask_code("`` a\n```\nb ``c") == "`` a\n   \n     "


def test_mask_code_does_not_open_a_fence_after_an_unclosed_run() -> None:
    assert _mask_code("` ```\nx") == "` ```\nx"
    assert _mask_code("`` ```\nx") == "`` ```\nx"


def test_extracts_markdown_inline_local_path() -> None:
    links = extract_links("See [guide](../docs/guide.md) please.\n")
    assert links == [ExtractedLink(raw="../docs/guide.md", kind="markdown", line=1)]


def test_extracts_markdown_image() -> None:
    links = extract_links("![alt](./images/diagram.png)\n")
    assert links == [ExtractedLink(raw="./images/diagram.png", kind="image", line=1)]


def test_extracts_reference_definition() -> None:
    links = extract_links("[guide]: ./guide.md\n")
    assert links == [ExtractedLink(raw="./guide.md", kind="ref", line=1)]


def test_extracts_wiki_path_and_labeled_wiki() -> None:
    text = "See [[docs/guide.md]] and [[docs/guide.md|Guide]].\n"
    links = extract_links(text)
    assert [link.kind for link in links] == ["wiki", "wiki"]
    assert _raws(text) == ["docs/guide.md", "docs/guide.md"]


def test_extracts_at_path_at_line_start_and_mid_line() -> None:
    text = "@./README.md\nAlso read @../docs/guide.md later.\n"
    links = extract_links(text)
    assert links == [
        ExtractedLink(raw="./README.md", kind="at", line=1),
        ExtractedLink(raw="../docs/guide.md", kind="at", line=2),
    ]


def test_skips_http_and_mailto_but_keeps_links_to_own_headings() -> None:
    text = "[web](https://example.com) [mail](mailto:a@b.com) [here](#section) [top](#)\n"
    text += "[ok](./local.md) [[#wiki]]\n"
    assert _raws(text) == ["#section", "./local.md"]


def test_skips_fenced_code_and_inline_backticks() -> None:
    text = (
        "```\n"
        "[hidden](./secret.md)\n"
        "@./hidden.md\n"
        "```\n"
        "Use `[nope](./code.md)` and then [ok](./real.md).\n"
    )
    assert _raws(text) == ["./real.md"]


def test_skips_tilde_fences() -> None:
    text = "~~~md\n[a](./a.md)\n```\n[b](./b.md)\n~~~\n[ok](./real.md)\n"
    assert extract_links(text) == [ExtractedLink(raw="./real.md", kind="markdown", line=6)]


def test_shorter_fence_inside_a_longer_one_does_not_close_it() -> None:
    text = "````md\n[a](./a.md)\n```\n[b](./b.md)\n```\n[c](./c.md)\n````\n[ok](./real.md)\n"
    assert extract_links(text) == [ExtractedLink(raw="./real.md", kind="markdown", line=8)]


def test_fence_with_an_info_string_does_not_close_the_block() -> None:
    assert _raws("```\n[a](./a.md)\n```py\n[b](./b.md)\n```\n[ok](./real.md)\n") == ["./real.md"]


def test_skips_fences_in_lists_and_block_quotes() -> None:
    text = "- ```\n  [a](./a.md)\n  ```\n\n> ~~~\n> [b](./b.md)\n> ~~~\n\n[ok](./real.md)\n"
    assert _raws(text) == ["./real.md"]


def test_fence_in_the_front_matter_does_not_reach_the_body() -> None:
    text = "---\nrelated: '[[page]]'\nnote: |\n  ```\n---\n[ok](./real.md)\n"
    assert extract_links(text) == [
        ExtractedLink(raw="page", kind="wiki", line=2),
        ExtractedLink(raw="./real.md", kind="markdown", line=6),
    ]


def test_skips_double_backtick_code_spans() -> None:
    text = "Write ``[[name]]`` or ``a ` [x](./tick.md)`` then [ok](./real.md).\n"
    assert _raws(text) == ["./real.md"]


def test_code_span_closes_only_at_a_run_of_the_same_length() -> None:
    # The ``` run inside does not close the `` span.
    text = "``[a](./a.md) ``` [b](./b.md)`` [c](./c.md)\n"
    assert _raws(text) == ["./c.md"]


def test_unclosed_backtick_run_is_literal_text() -> None:
    # No closing ``: the opening run is skipped whole, not reread as a single `.
    text = "Stray `` then [a](./a.md) and `x` [b](./b.md)\n"
    assert _raws(text) == ["./a.md", "./b.md"]


def test_code_span_does_not_close_across_a_blank_line() -> None:
    # A stray ` must not pair with a backtick in a later paragraph.
    text = "Stray ` tick here.\n\n[a](a.md)\n\n- [b](b.md)\n\n## H\n\nuse `x` ok [c](c.md)\n"
    assert _raws(text) == ["a.md", "b.md", "c.md"]


def test_whitespace_only_line_ends_the_paragraph_for_code_spans() -> None:
    text = "Stray ` tick\r\n  \t\r\n[a](a.md) and `x`\n"
    assert _raws(text) == ["a.md"]


def test_code_span_still_spans_a_line_break_within_a_paragraph() -> None:
    text = "Use `[hidden](./h.md)\nstill code` then [ok](./real.md).\n"
    assert _raws(text) == ["./real.md"]


def test_skips_user_mentions() -> None:
    assert extract_links("Thanks @user and @./README.md\n") == [
        ExtractedLink(raw="./README.md", kind="at", line=1)
    ]


def test_keeps_anchor_in_raw_and_records_line_numbers() -> None:
    text = "Intro\nSee [x](./a.md#section) and [y](./b.md).\n"
    assert extract_links(text) == [
        ExtractedLink(raw="./a.md#section", kind="markdown", line=2),
        ExtractedLink(raw="./b.md", kind="markdown", line=2),
    ]


def test_returns_an_empty_list_when_there_is_no_link() -> None:
    assert extract_links("") == []
    assert extract_links("plain text\n") == []


def test_skips_remote_and_blank_reference_definitions() -> None:
    text = "[a]: https://example.com\n[b]: #section\n[c]: <  >\n[d]: ./d.md\n"
    assert extract_links(text) == [
        ExtractedLink(raw="#section", kind="ref", line=2),
        ExtractedLink(raw="./d.md", kind="ref", line=4),
    ]


def test_skips_remote_anchor_only_and_blank_wiki_targets() -> None:
    text = "[[HTTPS://example.com]] [[#section]] [[   ]] [[ page.md#s |Label]]\n"
    assert extract_links(text) == [ExtractedLink(raw="page.md#s", kind="wiki", line=1)]


def test_does_not_double_count_at_path_inside_reference_definition() -> None:
    assert extract_links("[x]: @./a.md\n") == [ExtractedLink(raw="@./a.md", kind="ref", line=1)]


def test_does_not_double_count_at_path_inside_wiki_link() -> None:
    assert extract_links("[[@./a.md]]\n") == [ExtractedLink(raw="@./a.md", kind="wiki", line=1)]


def test_returns_links_of_all_kinds_in_document_order() -> None:
    text = "@./at.md\n[[wiki.md]]\n[r]: <ref.md>\n![i](img.png) [m](<md.md> 'title')\n"
    assert extract_links(text) == [
        ExtractedLink(raw="./at.md", kind="at", line=1),
        ExtractedLink(raw="wiki.md", kind="wiki", line=2),
        ExtractedLink(raw="ref.md", kind="ref", line=3),
        ExtractedLink(raw="img.png", kind="image", line=4),
        ExtractedLink(raw="md.md", kind="markdown", line=4),
    ]


def test_at_raw_is_the_matched_text_without_cleaning() -> None:
    assert extract_links("see @./a.md> and @../b.md#s\n") == [
        ExtractedLink(raw="./a.md>", kind="at", line=1),
        ExtractedLink(raw="../b.md#s", kind="at", line=1),
    ]


def test_skipped_remote_link_does_not_hide_an_at_path_inside_it() -> None:
    assert extract_links("[x](https://e.com/@./a.md)\n") == [
        ExtractedLink(raw="./a.md)", kind="at", line=1)
    ]


def test_does_not_double_count_at_path_inside_markdown_url() -> None:
    assert extract_links("[x](@./README.md)\n") == [
        ExtractedLink(raw="@./README.md", kind="markdown", line=1)
    ]
