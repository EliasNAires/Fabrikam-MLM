import uuid
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import select

from app.api.positions import delete_blob_prefix_dependency
from app.main import app
from app.models import Candidate, Position, Report, Template, User
from app.services.seed import DEFAULT_SEED_PASSWORD
from tests.conftest import AsyncSessionAdapter


async def _sign_in(client: httpx.AsyncClient, email: str) -> None:
    response = await client.post(
        "/api/auth/login",
        json={"email": email, "password": DEFAULT_SEED_PASSWORD},
    )
    assert response.status_code == 200


async def test_positions_require_authentication(api_client: httpx.AsyncClient) -> None:
    assert (await api_client.get("/api/positions")).status_code == 401
    assert (
        await api_client.post(
            "/api/positions",
            json={"job_title": "CFO", "hiring_company": "Halden"},
        )
    ).status_code == 401


async def test_consultant_and_manager_share_position_visibility_and_can_create_and_edit(
    api_client: httpx.AsyncClient,
    seeded_users: dict[str, User],
) -> None:
    await _sign_in(api_client, "clara.whitfield@fabrikam.example")

    created = await api_client.post(
        "/api/positions",
        json={
            "job_title": "  Chief Financial Officer  ",
            "hiring_company": " Halden Maritime Group ",
        },
    )
    assert created.status_code == 201
    body = created.json()
    assert body["job_title"] == "Chief Financial Officer"
    assert body["hiring_company"] == "Halden Maritime Group"
    assert body["created_by_name"] == "Clara Whitfield"
    assert body["candidate_count"] == 0
    assert body["ready_count"] == 0
    position_id = body["id"]

    # Blank values are rejected
    invalid = await api_client.post(
        "/api/positions",
        json={"job_title": "   ", "hiring_company": "Halden"},
    )
    assert invalid.status_code == 422

    # Manager sees Consultant's position and can update it
    await _sign_in(api_client, "daniel.okafor@fabrikam.example")
    listed = await api_client.get("/api/positions")
    assert listed.status_code == 200
    assert [p["id"] for p in listed.json()] == [position_id]

    updated = await api_client.patch(
        f"/api/positions/{position_id}",
        json={"job_title": "Group CFO"},
    )
    assert updated.status_code == 200
    assert updated.json()["job_title"] == "Group CFO"
    assert updated.json()["hiring_company"] == "Halden Maritime Group"


async def test_list_positions_orders_newest_first_with_candidate_and_ready_counts(
    api_client: httpx.AsyncClient,
    db_session: AsyncSessionAdapter,
    seeded_users: dict[str, User],
) -> None:
    clara = seeded_users["clara.whitfield@fabrikam.example"]
    daniel = seeded_users["daniel.okafor@fabrikam.example"]
    now = datetime.now(UTC)

    template = Template(
        uploaded_by=daniel.id,
        version_number=2,
        status="active",
        file_name="template_v2.docx",
        schema={"fields": []},
        docx_file_path="templates/v2.docx",
    )
    older = Position(
        created_by=clara.id,
        job_title="Older Role",
        hiring_company="Acme",
        created_at=now - timedelta(days=2),
    )
    newer = Position(
        created_by=daniel.id,
        job_title="Newer Role",
        hiring_company="Beta",
        created_at=now,
    )
    db_session.add_all([template, older, newer])
    await db_session.flush()

    c1 = Candidate(
        position_id=older.id,
        full_name="Amelia Castellano",
        cv_file_path=f"positions/{older.id}/cvs/c1.pdf",
    )
    c2 = Candidate(
        position_id=older.id,
        full_name="Tobias Fenwick",
        cv_file_path=f"positions/{older.id}/cvs/c2.pdf",
    )
    db_session.add_all([c1, c2])
    await db_session.flush()

    db_session.add_all(
        [
            Report(
                candidate_id=c1.id,
                template_id=template.id,
                generated_by=clara.id,
                status="ready",
                extracted_data={},
                blank_fields=[],
                docx_file_path=f"positions/{older.id}/reports/Amelia_Castellano.docx",
            ),
            Report(
                candidate_id=c2.id,
                template_id=template.id,
                generated_by=daniel.id,
                status="extracting",
                extracted_data={},
                blank_fields=["Phone"],
                docx_file_path=f"positions/{older.id}/reports/Tobias_Fenwick.docx",
            ),
        ]
    )
    await db_session.commit()

    await _sign_in(api_client, clara.email)
    response = await api_client.get("/api/positions")
    assert response.status_code == 200
    items = response.json()
    assert [item["job_title"] for item in items] == ["Newer Role", "Older Role"]
    assert items[0]["candidate_count"] == 0
    assert items[0]["ready_count"] == 0
    assert items[1]["candidate_count"] == 2
    assert items[1]["ready_count"] == 1


async def test_list_positions_uses_single_aggregate_query_without_extracted_data(
    api_client: httpx.AsyncClient,
    db_session: AsyncSessionAdapter,
    seeded_users: dict[str, User],
) -> None:
    from sqlalchemy import event as sa_event

    clara = seeded_users["clara.whitfield@fabrikam.example"]
    daniel = seeded_users["daniel.okafor@fabrikam.example"]
    template = Template(
        uploaded_by=daniel.id,
        version_number=1,
        status="active",
        file_name="template_v1.docx",
        schema={"fields": []},
        docx_file_path="templates/v1.docx",
    )
    pos = Position(created_by=clara.id, job_title="CFO", hiring_company="Halden")
    db_session.add_all([template, pos])
    await db_session.flush()

    cand = Candidate(
        position_id=pos.id,
        full_name="Amelia Castellano",
        cv_file_path=f"positions/{pos.id}/cvs/c1.pdf",
    )
    db_session.add(cand)
    await db_session.flush()
    db_session.add(
        Report(
            candidate_id=cand.id,
            template_id=template.id,
            generated_by=clara.id,
            status="ready",
            extracted_data={"bio": "very large payload"},
            blank_fields=[],
            docx_file_path=f"positions/{pos.id}/reports/c1.docx",
        )
    )
    await db_session.commit()

    await _sign_in(api_client, clara.email)

    executed_sql: list[str] = []
    engine = db_session._session.bind
    assert engine is not None

    def _capture_sql(
        _conn: object, _cursor: object, statement: str, *_args: object
    ) -> None:
        executed_sql.append(statement)

    sa_event.listen(engine, "before_cursor_execute", _capture_sql)
    try:
        response = await api_client.get("/api/positions")
    finally:
        sa_event.remove(engine, "before_cursor_execute", _capture_sql)

    assert response.status_code == 200
    items = response.json()
    assert len(items) == 1
    assert items[0]["candidate_count"] == 1
    assert items[0]["ready_count"] == 1
    assert items[0]["created_by_name"] == "Clara Whitfield"

    # Exclude the auth user lookup (SELECT ... FROM users WHERE users.id = ...).
    position_queries = [
        sql for sql in executed_sql if "FROM POSITIONS" in sql.upper()
    ]
    non_auth_queries = [
        sql
        for sql in executed_sql
        if not (
            "FROM USERS" in sql.upper()
            and "FROM POSITIONS" not in sql.upper()
        )
    ]
    assert len(position_queries) == 1
    assert len(non_auth_queries) == 1
    assert all("EXTRACTED_DATA" not in sql.upper() for sql in executed_sql)


async def test_get_position_returns_detail_with_duplicates_and_active_template_version(
    api_client: httpx.AsyncClient,
    db_session: AsyncSessionAdapter,
    seeded_users: dict[str, User],
) -> None:
    clara = seeded_users["clara.whitfield@fabrikam.example"]
    daniel = seeded_users["daniel.okafor@fabrikam.example"]

    template = Template(
        uploaded_by=daniel.id,
        version_number=3,
        status="active",
        file_name="template_v3.docx",
        schema={"fields": []},
        docx_file_path="templates/v3.docx",
    )
    position = Position(
        created_by=clara.id,
        job_title="General Counsel",
        hiring_company="Ashcombe Energy",
    )
    db_session.add_all([template, position])
    await db_session.flush()

    c1 = Candidate(
        position_id=position.id,
        full_name="James Whitlock",
        cv_file_path=f"positions/{position.id}/cvs/c1.pdf",
    )
    c2 = Candidate(
        position_id=position.id,
        full_name="james   whitlock",
        cv_file_path=f"positions/{position.id}/cvs/c2.pdf",
    )
    other_position = Position(
        created_by=daniel.id,
        job_title="Chief Legal Officer",
        hiring_company="Other Corp",
    )
    db_session.add(other_position)
    await db_session.flush()
    c_other = Candidate(
        position_id=other_position.id,
        full_name="James Whitlock",
        cv_file_path=f"positions/{other_position.id}/cvs/c3.pdf",
    )
    db_session.add_all([c1, c2, c_other])
    await db_session.flush()

    db_session.add_all(
        [
            Report(
                candidate_id=c1.id,
                template_id=template.id,
                generated_by=clara.id,
                status="ready",
                extracted_data={"current_role": "Deputy GC", "current_company": "Corran Power"},
                blank_fields=["Phone"],
                docx_file_path=f"positions/{position.id}/reports/Whitlock_James.docx",
            ),
            Report(
                candidate_id=c2.id,
                template_id=template.id,
                generated_by=daniel.id,
                status="ready",
                extracted_data={},
                blank_fields=[],
                docx_file_path=f"positions/{position.id}/reports/Whitlock_James_2.docx",
            ),
            Report(
                candidate_id=c_other.id,
                template_id=template.id,
                generated_by=daniel.id,
                status="ready",
                extracted_data={},
                blank_fields=[],
                docx_file_path=f"positions/{other_position.id}/reports/Whitlock_James_3.docx",
            ),
        ]
    )
    await db_session.commit()

    await _sign_in(api_client, clara.email)
    detail = await api_client.get(f"/api/positions/{position.id}")
    assert detail.status_code == 200
    payload = detail.json()
    assert payload["active_template_version"] == 3
    assert len(payload["candidates"]) == 2

    by_id = {c["id"]: c for c in payload["candidates"]}
    assert by_id[str(c1.id)]["headline"] == "Deputy GC · Corran Power"
    assert by_id[str(c1.id)]["report_file_name"] == "James_Whitlock.docx"
    assert by_id[str(c1.id)]["blank_fields"] == ["Phone"]
    assert by_id[str(c1.id)]["duplicate_of"] == [
        f"james   whitlock (prepared by {daniel.email})"
    ]
    assert by_id[str(c2.id)]["headline"] is None
    assert by_id[str(c2.id)]["duplicate_of"] == [
        f"James Whitlock (Deputy GC · Corran Power · prepared by {clara.email})"
    ]

    # Candidate with the same name in a separate position is not flagged as a duplicate
    other_detail = await api_client.get(f"/api/positions/{other_position.id}")
    assert other_detail.status_code == 200
    assert other_detail.json()["candidates"][0]["duplicate_of"] == []

    missing = await api_client.get(f"/api/positions/{uuid.uuid4()}")
    assert missing.status_code == 404


async def test_delete_position_is_manager_only_and_cascades_db_and_blobs(
    api_client: httpx.AsyncClient,
    db_session: AsyncSessionAdapter,
    seeded_users: dict[str, User],
) -> None:
    clara = seeded_users["clara.whitfield@fabrikam.example"]
    daniel = seeded_users["daniel.okafor@fabrikam.example"]

    deleted_prefixes: list[str] = []

    async def _fake_delete_prefix(prefix: str) -> None:
        deleted_prefixes.append(prefix)

    app.dependency_overrides[delete_blob_prefix_dependency] = lambda: _fake_delete_prefix

    template = Template(
        uploaded_by=daniel.id,
        version_number=1,
        status="active",
        file_name="template_v1.docx",
        schema={"fields": []},
        docx_file_path="templates/v1.docx",
    )
    position = Position(
        created_by=clara.id,
        job_title="CFO",
        hiring_company="Halden",
    )
    db_session.add_all([template, position])
    await db_session.flush()

    candidate = Candidate(
        position_id=position.id,
        full_name="Amelia Castellano",
        cv_file_path=f"positions/{position.id}/cvs/c1.pdf",
    )
    db_session.add(candidate)
    await db_session.flush()

    db_session.add(
        Report(
            candidate_id=candidate.id,
            template_id=template.id,
            generated_by=clara.id,
            status="ready",
            extracted_data={},
            blank_fields=[],
            docx_file_path=f"positions/{position.id}/reports/c1.docx",
        )
    )
    await db_session.commit()

    # Consultant is forbidden
    await _sign_in(api_client, clara.email)
    forbidden = await api_client.delete(f"/api/positions/{position.id}")
    assert forbidden.status_code == 403
    assert deleted_prefixes == []

    # Manager succeeds and cascades
    await _sign_in(api_client, daniel.email)
    deleted = await api_client.delete(f"/api/positions/{position.id}")
    assert deleted.status_code == 204
    assert deleted_prefixes == [f"positions/{position.id}/"]
    assert await db_session.get(Position, position.id) is None
    assert (await db_session.scalars(select(Candidate))).all() == []
    assert (await db_session.scalars(select(Report))).all() == []
    # Templates are never deleted when a position is deleted
    assert await db_session.get(Template, template.id) is not None
