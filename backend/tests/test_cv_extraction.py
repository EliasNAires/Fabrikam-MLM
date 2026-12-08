import json
from copy import deepcopy
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from openai import RateLimitError

from app.adapters.ai import AzureOpenAIClient, MockAIClient, StructuredAIResult
from app.config import Settings
from app.services.cv_extraction import (
    CLASSIFY_MAX_OUTPUT_TOKENS,
    CLASSIFY_REASONING_MAX_OUTPUT_TOKENS,
    EXTRACT_CEILING_OUTPUT_TOKENS,
    EXTRACT_MIN_OUTPUT_TOKENS,
    EXTRACT_OUTPUT_HEADROOM_TOKENS,
    EXTRACT_VISION_OUTPUT_TOKENS_PER_PAGE,
    PROVISIONED_TPM_LIMIT,
    apply_ordering_instructions,
    build_extraction_schema,
    classify_cv,
    classify_max_output_tokens,
    extract_cv_fields,
    extract_max_output_tokens,
    extract_output_ceiling,
)
from app.services.pdf_ingestion import PdfPayload
from app.services.token_bucket import SlidingWindowTokenBucket, estimate_input_tokens


def _sample_template_schema(*, with_bold_instruction: bool = False) -> dict[str, Any]:
    instructions = (
        [
            {
                "id": "inst_1",
                "text": "Bold the most important degree in Education.",
                "anchors": ["p15"],
            }
        ]
        if with_bold_instruction
        else []
    )
    return {
        "date_format": "D MMMM YYYY",
        "cover_metadata": [
            {
                "kind": "candidate_name",
                "label": "Candidate Name",
                "anchor": "p0",
                "fill_pattern": "whole_line",
                "placeholder": None,
            }
        ],
        "fields": [
            {
                "key": "email",
                "label": "Email",
                "kind": "single",
                "kind_label": "Contact detail",
                "section": "Personal Details",
                "targets": [
                    {
                        "anchor": "t0_r0_c1",
                        "label_anchor": "t0_r0_c0",
                        "fill_pattern": "table_cell",
                        "placeholder": None,
                    }
                ],
                "extra_example_anchors": [],
                "lock": "contact",
                "missing_policy": "leave_blank",
            },
            {
                "key": "mobile",
                "label": "Mobile",
                "kind": "single",
                "kind_label": "Contact detail",
                "section": "Personal Details",
                "targets": [
                    {
                        "anchor": "t0_r1_c1",
                        "label_anchor": "t0_r1_c0",
                        "fill_pattern": "table_cell",
                        "placeholder": None,
                    }
                ],
                "extra_example_anchors": [],
                "lock": "contact",
                "missing_policy": "leave_blank",
            },
            {
                "key": "languages",
                "label": "Languages",
                "kind": "list",
                "kind_label": "List",
                "section": "Personal Details",
                "targets": [
                    {
                        "anchor": "p5",
                        "label_anchor": None,
                        "fill_pattern": "whole_line",
                        "placeholder": None,
                    }
                ],
                "extra_example_anchors": [],
                "lock": None,
                "missing_policy": "remove_line",
            },
            {
                "key": "education",
                "label": "Education",
                "kind": "section_list",
                "kind_label": "Section · list",
                "section": "Education",
                "targets": [
                    {
                        "anchor": "p8",
                        "label_anchor": None,
                        "fill_pattern": "whole_line",
                        "placeholder": None,
                    }
                ],
                "extra_example_anchors": ["p9"],
                "lock": None,
                "missing_policy": "leave_blank",
            },
            {
                "key": "professional_career",
                "label": "Professional Career",
                "kind": "section_nested",
                "kind_label": "Section · nested list",
                "section": "Professional Career",
                "targets": [
                    {
                        "anchor": "p11",
                        "label_anchor": None,
                        "fill_pattern": "whole_line",
                        "placeholder": None,
                    }
                ],
                "extra_example_anchors": ["p12"],
                "lock": None,
                "missing_policy": "leave_blank",
            },
            {
                "key": "comments",
                "label": "Comments",
                "kind": "single",
                "kind_label": "Filled in by hand",
                "section": "Comments",
                "targets": [
                    {
                        "anchor": "p20",
                        "label_anchor": None,
                        "fill_pattern": "whole_line",
                        "placeholder": "[Write your comments on the candidate here.]",
                    }
                ],
                "extra_example_anchors": [],
                "lock": "manual",
                "missing_policy": "keep_placeholder",
            },
        ],
        "instructions": instructions,
    }


def _career_template(instruction: str) -> dict[str, Any]:
    schema = _sample_template_schema()
    schema["instructions"] = [{"text": instruction}]
    return schema


def _company(name: str, period: str | None, *role_periods: str | None) -> dict[str, Any]:
    return {
        "company": name,
        "company_period": period,
        "company_description": None,
        "roles": [
            {"period": role_period, "title": f"Role {i}", "highlights": []}
            for i, role_period in enumerate(role_periods)
        ],
    }


@pytest.mark.parametrize(
    ("instruction", "company_order", "role_order"),
    [
        (
            "List Professional Career in chronological order (oldest first).",
            ["Earlier", "Later"],
            ["2019 – 2022", "2022 – Present"],
        ),
        (
            "List Professional Career in reverse chronological order.",
            ["Later", "Earlier"],
            ["2022 – Present", "2019 – 2022"],
        ),
    ],
)
def test_ordering_sorts_concurrent_companies_and_roles(
    instruction: str, company_order: list[str], role_order: list[str]
) -> None:
    companies = [
        _company("Later", "2021 – Present"),
        _company("Earlier", "2019 – Present", *reversed(role_order)),
    ]
    if "reverse" in instruction:
        companies.reverse()
    data = {"fields": {"professional_career": companies}}

    result = apply_ordering_instructions(data, _career_template(instruction))

    career = result["fields"]["professional_career"]
    assert [company["company"] for company in career] == company_order
    earlier = next(company for company in career if company["company"] == "Earlier")
    assert [role["period"] for role in earlier["roles"]] == role_order


def test_bold_instruction_leaves_career_order_unchanged() -> None:
    data = {
        "fields": {
            "professional_career": [
                _company("Later", "2021 – Present", "2023 – Present", "2021 – 2023"),
                _company("Earlier", "2019 – Present"),
            ]
        }
    }
    original = deepcopy(data)

    result = apply_ordering_instructions(
        data, _career_template("Bold the most important role in Professional Career.")
    )

    assert result == original


def test_ordering_uses_earliest_role_year_and_keeps_unknown_years_last() -> None:
    data = {
        "fields": {
            "professional_career": [
                _company("Unknown first", None, None),
                _company("Dated", "2020 – Present"),
                _company("Unknown second", "Undated", "Present"),
                _company("Role dates", None, "2023 – Present", "2018 – 2023"),
            ]
        }
    }

    result = apply_ordering_instructions(
        data, _career_template("List Professional Career in chronological order (oldest first).")
    )

    assert [company["company"] for company in result["fields"]["professional_career"]] == [
        "Role dates",
        "Dated",
        "Unknown first",
        "Unknown second",
    ]


def test_ordering_preserves_separate_boomerang_employer_blocks() -> None:
    recent = _company("Returning employer", "2021 – Present", "2021 – Present")
    middle = _company("Other employer", "2018 – 2021", "2018 – 2021")
    early = _company("Returning employer", "2015 – 2018", "2015 – 2018")
    expected = deepcopy([early, middle, recent])
    data = {"fields": {"professional_career": [recent, middle, early]}}

    result = apply_ordering_instructions(
        data, _career_template("List Professional Career in chronological order (oldest first).")
    )

    assert result["fields"]["professional_career"] == expected


@pytest.mark.asyncio
async def test_extract_orders_career_returned_by_ai() -> None:
    captured: dict[str, Any] = {}
    later = _company("Later", "2021 – Present")
    earlier = _company("Earlier", "2019 – Present", "2022 – Present", "2019 – 2022")
    expected_earlier = deepcopy(earlier)
    expected_earlier["roles"].reverse()

    class RecordingAI:
        async def generate_structured_with_usage(
            self,
            *,
            instructions: str,
            input_text: str,
            schema: dict[str, Any],
            input_images: tuple[bytes, ...] = (),
            max_output_tokens: int | None = None,
        ) -> StructuredAIResult:
            captured["instructions"] = instructions
            return StructuredAIResult(
                data={
                    "full_name": "Alex Mercer",
                    "current_role": None,
                    "current_company": "Later",
                    "fields": {"professional_career": [later, earlier]},
                },
                total_tokens=900,
            )

    instruction = "List Professional Career in chronological order (oldest first)."
    result = await extract_cv_fields(
        PdfPayload("alex_cv.pdf", "text", "Alex Mercer", (), 1, False),
        template_schema=_career_template(instruction),
        ai_client=RecordingAI(),
    )

    assert instruction in captured["instructions"]
    assert result["fields"]["professional_career"] == [expected_earlier, later]


def test_dynamic_extraction_schema_skips_manual_slots_and_includes_core_headline_fields() -> None:
    schema = build_extraction_schema(_sample_template_schema())

    assert schema["title"] == "CandidateExtractionResult"
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == {"full_name", "current_role", "current_company", "fields"}

    field_props = schema["properties"]["fields"]["properties"]
    assert "comments" not in field_props  # lock == "manual" must be skipped
    assert field_props["email"]["type"] == ["string", "null"]
    assert field_props["languages"]["type"] == "array"
    assert field_props["education"]["items"]["properties"]["is_primary"]["type"] == "boolean"
    assert field_props["professional_career"]["items"]["properties"]["roles"]["type"] == "array"


def test_classify_max_output_tokens_bumps_for_reasoning_models() -> None:
    assert classify_max_output_tokens("gpt-5.1-2025-11-13") == CLASSIFY_MAX_OUTPUT_TOKENS
    assert classify_max_output_tokens("o3-mini") == CLASSIFY_REASONING_MAX_OUTPUT_TOKENS
    assert classify_max_output_tokens("o1-preview") == CLASSIFY_REASONING_MAX_OUTPUT_TOKENS


@pytest.mark.asyncio
async def test_classify_slices_text_to_2000_chars_and_vision_to_page_one_only() -> None:
    captured: list[dict[str, Any]] = []

    class RecordingAI:
        async def generate_structured_with_usage(
            self,
            *,
            instructions: str,
            input_text: str,
            schema: dict[str, Any],
            input_images: tuple[bytes, ...] = (),
            max_output_tokens: int | None = None,
        ) -> StructuredAIResult:
            captured.append(
                {
                    "instructions": instructions,
                    "input_text": input_text,
                    "schema": schema,
                    "input_images": input_images,
                    "max_output_tokens": max_output_tokens,
                }
            )
            return StructuredAIResult(
                data={"is_cv": True, "is_english": True, "reason": "Valid English CV"},
                total_tokens=120,
            )

    ai = RecordingAI()
    bucket = SlidingWindowTokenBucket(tpm_limit=10_000)

    long_text = "A" * 3_500
    text_payload = PdfPayload(
        file_name="long_cv.pdf",
        mode="text",
        text=long_text,
        page_images=(),
        page_count=3,
        truncated=False,
    )
    result_text = await classify_cv(text_payload, ai_client=ai, token_bucket=bucket)
    assert result_text.is_cv is True
    assert result_text.is_english is True
    assert "main prose" in captured[0]["instructions"].lower()
    assert len(captured[0]["input_text"]) < 2_200
    assert captured[0]["max_output_tokens"] == CLASSIFY_MAX_OUTPUT_TOKENS

    vision_payload = PdfPayload(
        file_name="scanned_cv.pdf",
        mode="vision",
        text="",
        page_images=(b"png-page-1", b"png-page-2", b"png-page-3"),
        page_count=3,
        truncated=False,
    )
    await classify_cv(vision_payload, ai_client=ai, token_bucket=bucket)
    assert captured[1]["input_images"] == (b"png-page-1",)


@pytest.mark.asyncio
async def test_extract_injects_kerning_and_template_instructions_and_caps_tokens() -> None:
    captured: dict[str, Any] = {}

    class RecordingAI:
        async def generate_structured_with_usage(
            self,
            *,
            instructions: str,
            input_text: str,
            schema: dict[str, Any],
            input_images: tuple[bytes, ...] = (),
            max_output_tokens: int | None = None,
        ) -> StructuredAIResult:
            captured["instructions"] = instructions
            captured["max_output_tokens"] = max_output_tokens
            return StructuredAIResult(
                data={
                    "full_name": "Alex Mercer",
                    "current_role": "VP Finance",
                    "current_company": "Nordic Grid",
                    "fields": {
                        "email": "alex@example.test",
                        "mobile": None,
                        "languages": ["English"],
                        "education": [
                            {
                                "period": "2010",
                                "title": "MBA",
                                "details": "Business School",
                                "is_primary": True,
                            }
                        ],
                        "professional_career": [],
                    },
                },
                total_tokens=900,
            )

    payload = PdfPayload(
        file_name="alex_cv.pdf",
        mode="text",
        text="A l e x  M e r c e r\nVP Finance at Nordic Grid",
        page_images=(),
        page_count=1,
        truncated=False,
    )
    bucket = SlidingWindowTokenBucket(tpm_limit=10_000)
    extracted = await extract_cv_fields(
        payload,
        template_schema=_sample_template_schema(with_bold_instruction=True),
        ai_client=RecordingAI(),
        token_bucket=bucket,
    )

    assert extracted["full_name"] == "Alex Mercer"
    assert captured["max_output_tokens"] == EXTRACT_MIN_OUTPUT_TOKENS
    assert "kerning" in captured["instructions"].lower()
    assert "Bold the most important degree" in captured["instructions"]
    assert bucket.used_tokens() == 900


@pytest.mark.parametrize("text_length", [10, 4_000, 8_000, 40_000])
def test_extract_text_cap_scales_with_cv_size(text_length: int) -> None:
    text = "A" * text_length
    payload = PdfPayload("cv.pdf", "text", text, (), 1, False)
    budget = estimate_input_tokens(text) + EXTRACT_OUTPUT_HEADROOM_TOKENS
    ceiling = EXTRACT_CEILING_OUTPUT_TOKENS

    cap = extract_max_output_tokens(payload, ceiling=ceiling)

    if budget < EXTRACT_MIN_OUTPUT_TOKENS:
        assert cap == EXTRACT_MIN_OUTPUT_TOKENS
    elif budget > ceiling:
        assert cap == ceiling
    else:
        assert cap == budget


@pytest.mark.parametrize("pages", [1, 3, 20])
def test_extract_vision_cap_scales_with_pages(pages: int) -> None:
    payload = PdfPayload("cv.pdf", "vision", "", (b"page",) * pages, pages, False)
    budget = EXTRACT_OUTPUT_HEADROOM_TOKENS + EXTRACT_VISION_OUTPUT_TOKENS_PER_PAGE * pages

    assert extract_max_output_tokens(payload, ceiling=EXTRACT_CEILING_OUTPUT_TOKENS) == min(
        budget, EXTRACT_CEILING_OUTPUT_TOKENS
    )


@pytest.mark.parametrize(
    ("estimated_input", "bucket_limit", "expected"),
    [
        (100, None, EXTRACT_CEILING_OUTPUT_TOKENS),
        (7_000, 10_000_000, PROVISIONED_TPM_LIMIT - 7_000),
        (2_000, 4_000, 2_000),
        (PROVISIONED_TPM_LIMIT, 10_000_000, EXTRACT_MIN_OUTPUT_TOKENS),
        (2_000, 500, EXTRACT_MIN_OUTPUT_TOKENS),
    ],
)
def test_extract_ceiling_respects_quota_and_minimum(
    estimated_input: int, bucket_limit: int | None, expected: int
) -> None:
    assert extract_output_ceiling(estimated_input, bucket_limit) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("text_length", "always_fail", "expected_calls"),
    [(10, False, 2), (10, True, 2), (30_000, True, 1)],
    ids=["retry-succeeds", "retry-fails", "already-at-ceiling"],
)
async def test_extract_retries_truncated_json_only_below_ceiling(
    text_length: int, always_fail: bool, expected_calls: int
) -> None:
    calls: list[dict[str, Any]] = []
    error = json.JSONDecodeError("Truncated JSON", '{"full_name":', 13)
    data = {"full_name": "Alex Mercer", "current_role": None, "current_company": None, "fields": {}}

    class TruncatingAI:
        async def generate_structured_with_usage(self, **kwargs: Any) -> StructuredAIResult:
            calls.append(kwargs)
            if always_fail or len(calls) == 1:
                raise error
            return StructuredAIResult(data=data, total_tokens=900)

    payload = PdfPayload("cv.pdf", "text", "A" * text_length, (), 1, False)
    extraction = extract_cv_fields(payload, template_schema={}, ai_client=TruncatingAI())
    if always_fail:
        with pytest.raises(json.JSONDecodeError) as exc_info:
            await extraction
        assert exc_info.value is error
    else:
        assert await extraction == data

    assert len(calls) == expected_calls
    first = calls[0]
    estimated_input = estimate_input_tokens(first["instructions"] + "\n" + first["input_text"])
    ceiling = extract_output_ceiling(estimated_input, None)
    assert calls[-1]["max_output_tokens"] == ceiling
    if expected_calls == 2:
        assert first["max_output_tokens"] == EXTRACT_MIN_OUTPUT_TOKENS
        assert first["max_output_tokens"] < ceiling


@pytest.mark.asyncio
async def test_mock_ai_deterministic_edge_case_triggers() -> None:
    mock_ai = MockAIClient()
    bucket = SlidingWindowTokenBucket(tpm_limit=10_000)
    schema = _sample_template_schema()

    cover_res = await classify_cv(
        PdfPayload("cover_letter_2026.pdf", "text", "Dear Hiring Team...", (), 1, False),
        ai_client=mock_ai,
        token_bucket=bucket,
    )
    assert cover_res.is_cv is False

    german_res = await classify_cv(
        PdfPayload("lebenslauf_german.pdf", "text", "Berufserfahrung...", (), 1, False),
        ai_client=mock_ai,
        token_bucket=bucket,
    )
    assert german_res.is_cv is True
    assert german_res.is_english is False

    missing_contact = await extract_cv_fields(
        PdfPayload(
            "missing_contact_candidate.pdf",
            "text",
            "Jordan Blake\nVP Operations at Meridian Corp\nEmail: jordan@example.test",
            (),
            1,
            False,
        ),
        template_schema=schema,
        ai_client=mock_ai,
        token_bucket=bucket,
    )
    assert missing_contact["fields"]["mobile"] is None
    assert missing_contact["fields"]["email"] is not None

    rate_limited = await extract_cv_fields(
        PdfPayload(
            "rate_limit_cv.pdf",
            "text",
            "Morgan Ellis\nCFO at Atlas Logistics",
            (),
            1,
            False,
        ),
        template_schema=schema,
        ai_client=mock_ai,
        token_bucket=bucket,
    )
    assert rate_limited["full_name"]
    assert mock_ai.simulated_rate_limits >= 1


@pytest.mark.asyncio
async def test_azure_openai_client_handles_vision_max_tokens_and_retry_after_ms() -> None:
    settings = Settings(
        mock_ai=False,
        ai_profile="azure",
        azure_openai_endpoint="https://example.openai.azure.com",
        azure_openai_api_key="test-key",
        azure_openai_deployment="EliasAires-EKQ7",
    )
    sleeps: list[float] = []

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    client = AzureOpenAIClient(settings, max_attempts=3, sleep=fake_sleep)

    calls: list[dict[str, Any]] = []

    async def fake_create(**kwargs: Any) -> Any:
        calls.append(kwargs)
        if len(calls) == 1:
            req = httpx.Request("POST", "https://example.openai.azure.com/openai/v1/responses")
            resp = httpx.Response(429, headers={"retry-after-ms": "250"}, request=req)
            raise RateLimitError("rate limited", response=resp, body=None)
        return SimpleNamespace(
            output_text='{"is_cv": true, "is_english": true, "reason": "ok"}',
            usage=SimpleNamespace(total_tokens=432),
        )

    client._client.responses.create = fake_create  # type: ignore[method-assign]

    result = await client.generate_structured_with_usage(
        instructions="Classify",
        input_text="Page 1",
        input_images=(b"\x89PNG\r\n\x1a\nfake",),
        max_output_tokens=150,
        schema={
            "title": "CvClassificationResult",
            "type": "object",
            "additionalProperties": False,
            "required": ["is_cv", "is_english", "reason"],
            "properties": {
                "is_cv": {"type": "boolean"},
                "is_english": {"type": "boolean"},
                "reason": {"type": "string"},
            },
        },
    )

    assert sleeps == [pytest.approx(0.25)]
    assert result.data["is_cv"] is True
    assert result.total_tokens == 432
    assert calls[0]["store"] is False
    assert calls[0]["max_output_tokens"] == 150
    assert calls[0]["input"][0]["content"][1]["type"] == "input_image"
