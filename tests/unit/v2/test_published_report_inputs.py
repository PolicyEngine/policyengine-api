"""What an author may send when publishing a saved report or editing its page.

Authors and tags are IDs from the website's ``authors.json`` and tag lists,
checked for form only; output cards are named by keys v3 defines, each at
most once for the report itself, for each household and for each variable a
household's chart draws. A page holds at most 100 blocks, each Markdown block at most
20,000 characters, and a summary of 1 to 300 characters. Its slug, the last
part of its address, is 1 to 100 lower-case letters and digits in words
joined by single hyphens. An output card takes the page's full width, or half
of it with the author's text beside it, and may have a caption. The page's
picture may have a credit, one line of 1 to 300 characters, which an edit
removes with null, and may show only on the research page's card.
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest
from pydantic import ValidationError

from policyengine_api.services.v2.published_reports.types import (
    PublicationCreateInput,
    PublicationUpdateInput,
    PublicationVersionInput,
)
from tests.unit.v2.published_report_support import (
    output_block,
    publication_body,
    without_run,
)

LONGEST_SLUG = "a" * 100
MALFORMED_SLUGS = [
    "",
    "a" * 101,
    "Child-tax-credit",
    "child tax credit",
    "child_tax_credit",
    "child--tax-credit",
    "-child-tax-credit",
    "child-tax-credit-",
    "child-tax-credit\n",
    "us/child-tax-credit",
    "crédit",
    615,
]
MALFORMED_LAYOUTS = [
    {"width": "third", "side_text": "Child poverty falls most."},
    {"width": None},
    {"width": "half"},
    {"width": "half", "side_text": None},
    {"width": "half", "side_text": ""},
    {"width": "half", "side_text": "  \n"},
    {"width": "half", "side_text": "s" * 20_001},
    {"width": "half", "side_text": "Text with a \x00 in it"},
    {"width": "full", "side_text": "Child poverty falls most."},
    {"side_text": "Child poverty falls most."},
    {"caption": ""},
    {"caption": "   "},
    {"caption": "c" * 501},
    {"caption": "Source:\nPolicyEngine"},
    {"caption": "Source: PolicyEngine\n"},
    {"caption": "Source:\rPolicyEngine"},
    {"caption": "Source:\u2028PolicyEngine"},
    {"caption": "A \x00 caption"},
    {"height": "half"},
]
HOUSEHOLD = {
    "report_id": "00000000-0000-0000-0000-0000000000a1",
    "run_id": "00000000-0000-0000-0000-0000000000b1",
    "name": "Married couple, two children",
}
OTHER_HOUSEHOLD = {**HOUSEHOLD, "report_id": "00000000-0000-0000-0000-0000000000a2"}
SIDES = {
    "baseline": "00000000-0000-0000-0000-0000000000c1",
    "reform": "00000000-0000-0000-0000-0000000000c2",
}
CHART = {
    "variable": "marginal_tax_rate",
    "across_earnings": SIDES,
    "at_own_earnings": SIDES,
}
MALFORMED_HOUSEHOLD_CARDS = [
    {"household": {}},
    {"household": {**HOUSEHOLD, "report_id": "615"}},
    {"household": {**HOUSEHOLD, "run_id": None}},
    {"household": {**HOUSEHOLD, "name": ""}},
    {"household": {**HOUSEHOLD, "name": "   "}},
    {"household": {**HOUSEHOLD, "name": "n" * 256}},
    {"household": {**HOUSEHOLD, "name": "The \x00 Lees"}},
    {"household": {**HOUSEHOLD, "name": None}},
    {"household": {**HOUSEHOLD, "income": 40_000}},
    {"chart": {}},
    {"chart": {**CHART, "variable": ""}},
    {"chart": {**CHART, "variable": "v" * 256}},
    {"chart": {**CHART, "variable": "marginal\x00tax_rate"}},
    {"chart": {**CHART, "across_earnings": None}},
    {"chart": {**CHART, "across_earnings": {"baseline": None}}},
    {"chart": {**CHART, "across_earnings": {"reform": SIDES["reform"]}}},
    {"chart": {**CHART, "at_own_earnings": {**SIDES, "baseline": "615"}}},
    {"chart": {**CHART, "values": [0.0, 0.3]}},
]
LONGEST_CREDIT = "c" * 300
MALFORMED_CREDITS = [
    "",
    "   ",
    "c" * 301,
    "Photo:\nJane Doe",
    "Photo: Jane Doe\n",
    "Photo:\rJane Doe",
    "Photo:\u2028Jane Doe",
    "Photo:\u2029Jane Doe",
    "Photo:\x85Jane Doe",
    "Photo:\vJane Doe",
    "Photo:\x1cJane Doe",
    "Photo: Jane \x00 Doe",
    615,
]


def _markdown(text: str) -> dict[str, str]:
    return {"type": "markdown", "markdown": text}


def _output(key: str) -> dict[str, str]:
    return {"type": "output", "output": key}


def test_a_publication_takes_its_run_fields_and_content() -> None:
    run_id = uuid4()

    publication = PublicationCreateInput.model_validate(publication_body(run_id))

    assert publication.run_id == run_id
    assert publication.author_ids == ["nikhil-woodruff"]
    assert [block.model_dump() for block in publication.content] == [
        _markdown("## Why this reform"),
        output_block("budgetary_impact"),
        output_block("poverty_impact"),
    ]


@pytest.mark.parametrize(
    "slug", ["ctc", "2026", "expanding-the-child-tax-credit", LONGEST_SLUG]
)
def test_a_page_is_published_at_the_slug_its_author_sends(slug: str) -> None:
    publication = PublicationCreateInput.model_validate(
        publication_body(uuid4(), slug=slug)
    )

    assert publication.slug == slug


@pytest.mark.parametrize("slug", [*MALFORMED_SLUGS, None])
def test_a_malformed_slug_is_refused(slug: object) -> None:
    with pytest.raises(ValidationError, match="slug"):
        PublicationCreateInput.model_validate(publication_body(uuid4(), slug=slug))


def test_a_publication_needs_a_slug() -> None:
    body = publication_body(uuid4())
    del body["slug"]

    with pytest.raises(ValidationError, match="slug"):
        PublicationCreateInput.model_validate(body)


@pytest.mark.parametrize("slug", [*MALFORMED_SLUGS, None])
def test_an_edit_refuses_a_malformed_slug(slug: object) -> None:
    with pytest.raises(ValidationError, match="slug"):
        PublicationUpdateInput.model_validate({"slug": slug})


@pytest.mark.parametrize(
    "layout",
    [
        {},
        {"width": "full"},
        {"width": "half", "side_text": "Child poverty falls most."},
        {"width": "half", "side_text": "s" * 20_000},
        {"caption": "Source: PolicyEngine, 2026."},
        {"caption": "c" * 500},
        {"caption": None, "side_text": None},
        {
            "width": "half",
            "side_text": "Child poverty falls most.\n\n- by half",
            "caption": "Source: **PolicyEngine**, 2026.",
        },
    ],
)
def test_a_card_keeps_the_layout_its_author_sends(layout: dict[str, Any]) -> None:
    publication = PublicationCreateInput.model_validate(
        publication_body(uuid4(), content=[{**_output("poverty_impact"), **layout}])
    )

    assert [block.model_dump() for block in publication.content] == [
        output_block("poverty_impact", **layout)
    ]


@pytest.mark.parametrize("layout", MALFORMED_LAYOUTS)
def test_a_malformed_card_layout_is_refused(layout: dict[str, Any]) -> None:
    content = [{**_output("poverty_impact"), **layout}]

    with pytest.raises(ValidationError, match="content"):
        PublicationCreateInput.model_validate(
            publication_body(uuid4(), content=content)
        )
    with pytest.raises(ValidationError, match="content"):
        PublicationUpdateInput.model_validate({"content": content})


def test_the_refusal_of_a_half_width_card_names_what_is_missing() -> None:
    with pytest.raises(ValidationError, match="half-width card needs side_text"):
        PublicationUpdateInput.model_validate(
            {"content": [{**_output("poverty_impact"), "width": "half"}]}
        )
    with pytest.raises(ValidationError, match="full-width card has no side_text"):
        PublicationUpdateInput.model_validate(
            {"content": [{**_output("poverty_impact"), "side_text": "Beside it"}]}
        )


@pytest.mark.parametrize(
    "layout",
    [
        {"width": "full"},
        {"width": "half"},
        {"caption": "Source: PolicyEngine, 2026."},
        {"side_text": "Child poverty falls most."},
    ],
)
def test_a_text_takes_no_card_layout(layout: dict[str, Any]) -> None:
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        PublicationCreateInput.model_validate(
            publication_body(uuid4(), content=[{**_markdown("Text"), **layout}])
        )


def test_tags_content_and_past_versions_have_defaults() -> None:
    body = {
        key: value
        for key, value in publication_body(uuid4()).items()
        if key not in {"tags", "content", "show_past_versions"}
    }

    publication = PublicationCreateInput.model_validate(body)

    assert publication.tags == []
    assert publication.content == []
    assert publication.show_past_versions is False


def test_a_page_has_no_credit_and_shows_its_picture_at_the_top_by_default() -> None:
    publication = PublicationCreateInput.model_validate(publication_body(uuid4()))

    assert publication.image_credit is None
    assert publication.hide_header_image is False


@pytest.mark.parametrize(
    "credit", ["Photo: Jane Doe / Unsplash", "Photo by **Jane**", LONGEST_CREDIT]
)
def test_a_picture_keeps_the_credit_its_author_sends(credit: str) -> None:
    publication = PublicationCreateInput.model_validate(
        publication_body(uuid4(), image_credit=credit)
    )
    edit = PublicationUpdateInput.model_validate({"image_credit": credit})

    assert publication.image_credit == credit
    assert edit.image_credit == credit


@pytest.mark.parametrize("credit", MALFORMED_CREDITS)
def test_a_malformed_picture_credit_is_refused(credit: object) -> None:
    with pytest.raises(ValidationError, match="image_credit"):
        PublicationCreateInput.model_validate(
            publication_body(uuid4(), image_credit=credit)
        )
    with pytest.raises(ValidationError, match="image_credit"):
        PublicationUpdateInput.model_validate({"image_credit": credit})


def test_a_publication_may_send_no_credit_as_null() -> None:
    publication = PublicationCreateInput.model_validate(
        publication_body(uuid4(), image_credit=None)
    )

    assert publication.image_credit is None


def test_the_refusal_of_a_credit_with_a_line_break_names_it() -> None:
    with pytest.raises(ValidationError, match="can't hold a line break"):
        PublicationUpdateInput.model_validate({"image_credit": "Photo:\nJane Doe"})


@pytest.mark.parametrize("hidden", [True, False])
def test_the_author_chooses_whether_the_picture_shows_only_on_its_card(
    hidden: bool,  # noqa: FBT001  # a test parameter
) -> None:
    publication = PublicationCreateInput.model_validate(
        publication_body(uuid4(), hide_header_image=hidden)
    )
    edit = PublicationUpdateInput.model_validate({"hide_header_image": hidden})

    assert publication.hide_header_image is hidden
    assert edit.hide_header_image is hidden


@pytest.mark.parametrize("hidden", ["yes", 1, None])
def test_a_malformed_setting_for_the_picture_is_refused(hidden: object) -> None:
    with pytest.raises(ValidationError, match="hide_header_image"):
        PublicationCreateInput.model_validate(
            publication_body(uuid4(), hide_header_image=hidden)
        )


def test_the_limits_themselves_are_accepted() -> None:
    publication = PublicationCreateInput.model_validate(
        publication_body(
            uuid4(),
            summary="s" * 300,
            author_ids=[f"author-{number}" for number in range(10)],
            tags=[f"tag-{number}" for number in range(20)],
            content=[_markdown("m" * 20_000)]
            + [_output(f"card_{number}") for number in range(99)],
        )
    )

    assert len(publication.content) == 100


@pytest.mark.parametrize(
    "changes",
    [
        {"summary": ""},
        {"summary": "s" * 301},
        {"author_ids": []},
        {"author_ids": [f"author-{number}" for number in range(11)]},
        {"author_ids": ["Nikhil-Woodruff"]},
        {"author_ids": ["nikhil woodruff"]},
        {"author_ids": ["nikhil--woodruff"]},
        {"author_ids": ["nikhil-woodruff", "nikhil-woodruff"]},
        {"author_ids": ["a" * 65]},
        {"tags": [f"tag-{number}" for number in range(21)]},
        {"tags": ["us_ca"]},
        {"tags": ["us", "us"]},
        {"content": [_markdown("")]},
        {"summary": "A\x00summary"},
        {"content": [_markdown("Text with a \x00 in it")]},
        {"content": [_markdown("m" * 20_001)]},
        {"content": [_output("budgetary_impact")] * 2},
        {"content": [_output(f"card_{number}") for number in range(101)]},
        {"content": [_output("Budgetary_impact")]},
        {"content": [_output("1_budget")]},
        {"content": [_output("budgetary-impact")]},
        {"content": [_output("c" * 65)]},
        {"content": [{"type": "html", "html": "<script></script>"}]},
        {"content": [{**_markdown("text"), "style": "bold"}]},
        {"show_past_versions": "yes"},
        {"run_id": "615"},
        {"owner_id": str(uuid4())},
    ],
)
def test_a_malformed_publication_is_refused(changes: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        PublicationCreateInput.model_validate({**publication_body(uuid4()), **changes})


def _checked_contents(content: list[dict[str, Any]]) -> list[list[Any]]:
    """Check the content as a publication, an edit and a new version send it."""
    version = PublicationVersionInput.model_validate(
        {"run_id": str(uuid4()), "content": content}
    )
    edit = PublicationUpdateInput.model_validate({"content": content})
    publication = PublicationCreateInput.model_validate(
        publication_body(uuid4(), content=content)
    )
    contents = [publication.content, edit.content, version.content]
    return [
        [block.model_dump(mode="json") for block in sent or []] for sent in contents
    ]


def test_two_households_may_have_the_same_card() -> None:
    """A card may repeat for the report, another household and another variable."""
    content = [
        output_block("net_income"),
        output_block("net_income", household=HOUSEHOLD),
        output_block("net_income", household=OTHER_HOUSEHOLD),
        output_block("earnings_chart", household=HOUSEHOLD, chart=CHART),
        output_block(
            "earnings_chart",
            household=HOUSEHOLD,
            chart={**CHART, "variable": "household_net_income"},
        ),
    ]

    assert _checked_contents(content) == [content] * 3


@pytest.mark.parametrize(
    ("layout", "named"),
    [
        ({}, "net_income"),
        ({"household": HOUSEHOLD}, HOUSEHOLD["report_id"]),
        ({"household": HOUSEHOLD, "chart": CHART}, "marginal_tax_rate"),
        ({"chart": CHART}, "marginal_tax_rate"),
    ],
)
def test_a_repeated_household_card_is_refused(
    layout: dict[str, Any], named: str
) -> None:
    """Another run, name or calculation of the household makes no other card."""
    card = output_block("net_income", **layout)
    repeated = {**card, "caption": "Again"}
    if "household" in layout:
        repeated["household"] = {
            **HOUSEHOLD,
            "run_id": str(uuid4()),
            "name": "The Lees",
        }
    if "chart" in layout:
        repeated["chart"] = {**CHART, "at_own_earnings": None}
    fields = {"content": [card, repeated]}

    refusal = f"output cards may name each at most once.*{named}"
    with pytest.raises(ValidationError, match=refusal):
        PublicationCreateInput.model_validate(publication_body(uuid4(), **fields))
    with pytest.raises(ValidationError, match=refusal):
        PublicationUpdateInput.model_validate(fields)
    with pytest.raises(ValidationError, match=refusal):
        PublicationVersionInput.model_validate({"run_id": str(uuid4()), **fields})


@pytest.mark.parametrize("layout", MALFORMED_HOUSEHOLD_CARDS)
def test_a_malformed_household_or_chart_is_refused(layout: dict[str, Any]) -> None:
    well_formed = output_block("earnings_chart", household=HOUSEHOLD, chart=CHART)
    malformed = {**well_formed, **layout}

    assert _checked_contents([well_formed]) == [[well_formed]] * 3
    with pytest.raises(ValidationError, match=next(iter(layout))):
        PublicationCreateInput.model_validate(
            publication_body(uuid4(), content=[malformed])
        )


def test_a_new_version_keeps_the_content_unless_it_sends_some() -> None:
    """Null would clear the page's content, so it is refused, as in an edit."""
    kept = PublicationVersionInput.model_validate({"run_id": str(uuid4())})
    emptied = PublicationVersionInput.model_validate(
        {"run_id": str(uuid4()), "content": []}
    )

    assert kept.content is None
    assert emptied.content == []
    with pytest.raises(ValidationError, match="content cannot be null"):
        PublicationVersionInput.model_validate(
            {"run_id": str(uuid4()), "content": None}
        )


def test_an_edit_takes_only_the_fields_sent() -> None:
    edit = PublicationUpdateInput.model_validate(
        {"tags": ["uk"], "content": [_markdown("New text")]}
    )

    assert edit.model_fields_set == {"tags", "content"}
    assert edit.tags == ["uk"]


@pytest.mark.parametrize(
    "field",
    [
        "slug",
        "summary",
        "author_ids",
        "tags",
        "content",
        "show_past_versions",
        "hide_header_image",
    ],
)
def test_an_edit_cannot_clear_a_field(field: str) -> None:
    with pytest.raises(ValidationError, match="cannot be null"):
        PublicationUpdateInput.model_validate({field: None})


@pytest.mark.parametrize(
    "changes",
    [
        {"author_ids": []},
        {"tags": ["us", "us"]},
        {"content": [_output("budgetary_impact")] * 2},
        {"run_id": str(uuid4())},
    ],
)
def test_an_edit_is_checked_as_a_publication_is(changes: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        PublicationUpdateInput.model_validate(changes)


def test_an_edit_removes_the_pictures_credit_with_null() -> None:
    edit = PublicationUpdateInput.model_validate({"image_credit": None})

    assert edit.model_fields_set == {"image_credit"}
    assert edit.image_credit is None


def test_an_edit_may_send_every_field_a_publication_has_but_its_run() -> None:
    edit = PublicationUpdateInput.model_validate(
        without_run(
            publication_body(
                uuid4(), image_credit="Photo: Jane Doe", hide_header_image=True
            )
        )
    )

    assert edit.model_fields_set == {
        "slug",
        "summary",
        "author_ids",
        "tags",
        "content",
        "show_past_versions",
        "image_credit",
        "hide_header_image",
    }


def test_an_edit_sends_at_least_one_field() -> None:
    with pytest.raises(ValidationError, match="at least one field"):
        PublicationUpdateInput.model_validate({})
