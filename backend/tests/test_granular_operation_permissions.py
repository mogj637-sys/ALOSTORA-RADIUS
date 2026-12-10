import secrets
from uuid import uuid4

from app.db.session import SessionLocal
from app.models.auth import AdminUser, Role
from app.models.core import Card, CardBatch, CardEvent, CardTemplate, Plan, PointOfSale, PosAccountEntry, PosInventoryMovement, PrintJob, PrintJobItem, Router
from app.models.user_manager import UserManagerSyncRun
from app.schemas.cards import CardStatusUpdateResponse


def _create_role_user(client, owner_headers, permissions, *, point_ids=None):
    role_code = "ci_permissions_" + secrets.token_hex(4)
    username = "ci_permissions_" + secrets.token_hex(4)
    password = "ci-permissions-user-password-123"
    role = client.post(
        "/api/v1/admins/roles",
        headers=owner_headers,
        json={"code": role_code, "name": "CI صلاحيات تفصيلية"},
    )
    assert role.status_code == 201, role.text
    granted = client.put(
        f"/api/v1/admins/roles/{role_code}/permissions",
        headers=owner_headers,
        json={"permission_codes": permissions},
    )
    assert granted.status_code == 200, granted.text
    created = client.post(
        "/api/v1/admins",
        headers=owner_headers,
        json={
            "username": username,
            "display_name": "CI صلاحيات تفصيلية",
            "password": password,
            "role_codes": [role_code],
            "point_of_sale_ids": point_ids or [],
        },
    )
    assert created.status_code == 201, created.text
    login = client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password},
    )
    assert login.status_code == 200, login.text
    return role_code, username, created.json()["id"], {
        "Authorization": f"Bearer {login.json()['access_token']}"
    }


def _cleanup_role_user(role_code, username):
    db = SessionLocal()
    user = db.query(AdminUser).filter_by(username=username).first()
    if user is not None:
        user.roles = []
        user.point_of_sales = []
        db.delete(user)
    role = db.query(Role).filter_by(code=role_code).first()
    if role is not None:
        role.permissions = []
        db.delete(role)
    db.commit()
    db.close()


def _cleanup_router(client, owner_headers, nas_identifier):
    db = SessionLocal()
    item = db.query(Router).filter_by(nas_identifier=nas_identifier).first()
    router_id = item.id if item is not None else None
    db.close()
    if router_id is not None:
        client.patch(
            f"/api/v1/routers/{router_id}",
            headers=owner_headers,
            json={"is_active": False},
        )
        client.delete(f"/api/v1/routers/{router_id}", headers=owner_headers)


def test_print_history_uses_printing_view_and_enforces_point_scope(owner_client):
    client, owner_headers, _ = owner_client
    point_a = client.post(
        "/api/v1/points-of-sale",
        headers=owner_headers,
        json={"code": "CI-PRINT-A-" + secrets.token_hex(3), "name": "CI نقطة الطباعة أ"},
    )
    point_b = client.post(
        "/api/v1/points-of-sale",
        headers=owner_headers,
        json={"code": "CI-PRINT-B-" + secrets.token_hex(3), "name": "CI نقطة الطباعة ب"},
    )
    assert point_a.status_code == 201, point_a.text
    assert point_b.status_code == 201, point_b.text
    plan = client.post(
        "/api/v1/plans",
        headers=owner_headers,
        json={
            "code": "CI-PRINT-PLAN-" + secrets.token_hex(3),
            "name": "CI باقة الطباعة",
            "price": "10.00",
        },
    )
    assert plan.status_code == 201, plan.text
    card = client.post(
        "/api/v1/cards/single",
        headers=owner_headers,
        json={
            "plan_id": plan.json()["id"],
            "username": "CI_PRINT_" + secrets.token_hex(5),
            "card_type": "username_only",
            "point_of_sale_id": point_a.json()["id"],
        },
    )
    assert card.status_code == 201, card.text
    printed = client.post(
        "/api/v1/print-jobs",
        headers=owner_headers,
        json={
            "idempotency_key": "ci-print-history-" + secrets.token_hex(6),
            "point_of_sale_id": point_a.json()["id"],
            "card_ids": [card.json()["id"]],
        },
    )
    assert printed.status_code == 201, printed.text
    card_b = client.post(
        "/api/v1/cards/single",
        headers=owner_headers,
        json={
            "plan_id": plan.json()["id"],
            "username": "CI_PRINT_" + secrets.token_hex(5),
            "card_type": "username_only",
            "point_of_sale_id": point_b.json()["id"],
        },
    )
    assert card_b.status_code == 201, card_b.text
    printed_b = client.post(
        "/api/v1/print-jobs",
        headers=owner_headers,
        json={
            "idempotency_key": "ci-print-history-" + secrets.token_hex(6),
            "point_of_sale_id": point_b.json()["id"],
            "card_ids": [card_b.json()["id"]],
        },
    )
    assert printed_b.status_code == 201, printed_b.text

    role_code, username, _, staff_headers = _create_role_user(
        client, owner_headers, ["printing.view"], point_ids=[point_a.json()["id"]]
    )
    try:
        identity = client.get("/api/v1/auth/me", headers=staff_headers)
        assert identity.status_code == 200
        assert identity.json()["permissions"] == ["printing.view"]
        assert client.get("/api/v1/points-of-sale", headers=staff_headers).status_code == 403

        history = client.get(
            f"/api/v1/print-jobs?point_of_sale_id={point_a.json()['id']}",
            headers=staff_headers,
        )
        assert history.status_code == 200, history.text
        assert len(history.json()) == 1
        assert history.json()[0]["point_of_sale_id"] == point_a.json()["id"]
        assert history.json()[0]["point_of_sale_name"] == point_a.json()["name"]
        assert "password" not in history.json()[0]["cards"][0]

        assigned_history = client.get("/api/v1/print-jobs?limit=100", headers=staff_headers)
        assert assigned_history.status_code == 200, assigned_history.text
        assert len(assigned_history.json()) == 1
        assert assigned_history.json()[0]["point_of_sale_id"] == point_a.json()["id"]
        assert "password" not in assigned_history.json()[0]["cards"][0]

        outside_scope = client.get(
            f"/api/v1/print-jobs?point_of_sale_id={point_b.json()['id']}",
            headers=staff_headers,
        )
        assert outside_scope.status_code == 403
    finally:
        _cleanup_role_user(role_code, username)


def test_plan_create_is_independent_from_plan_view(owner_client):
    client, owner_headers, _ = owner_client
    role_code = None
    username = None
    plan_code = "CI-CREATE-PLAN-" + secrets.token_hex(4).upper()

    try:
        role_code, username, _, create_headers = _create_role_user(
            client, owner_headers, ["plans.create"]
        )
        assert client.get(
            "/api/v1/plans?include_inactive=true", headers=create_headers
        ).status_code == 403

        created = client.post(
            "/api/v1/plans",
            headers=create_headers,
            json={"code": plan_code, "name": "CI باقة إنشاء مستقل", "price": "10.00"},
        )
        assert created.status_code == 201, created.text
        assert created.json()["code"] == plan_code

        # Creation does not grant permission to enumerate the plans catalogue.
        assert client.get(
            "/api/v1/plans?include_inactive=true", headers=create_headers
        ).status_code == 403
    finally:
        cleanup = SessionLocal()
        plan = cleanup.query(Plan).filter_by(code=plan_code).first()
        if plan is not None:
            cleanup.delete(plan)
        cleanup.commit()
        cleanup.close()
        if role_code and username:
            _cleanup_role_user(role_code, username)


def test_plan_operation_options_are_permission_scoped_and_return_minimal_fields(owner_client):
    client, owner_headers, _ = owner_client
    plan_code = "CI-PLAN-OPS-" + secrets.token_hex(4).upper()
    update_role = update_name = delete_role = delete_name = None

    try:
        created = client.post(
            "/api/v1/plans",
            headers=owner_headers,
            json={"code": plan_code, "name": "CI باقة العمليات", "price": "15.00"},
        )
        assert created.status_code == 201, created.text
        plan_id = created.json()["id"]

        update_role, update_name, _, update_headers = _create_role_user(
            client, owner_headers, ["plans.update"]
        )
        delete_role, delete_name, _, delete_headers = _create_role_user(
            client, owner_headers, ["plans.delete"]
        )

        assert client.get("/api/v1/plans?include_inactive=true", headers=update_headers).status_code == 403
        assert client.get("/api/v1/plans?include_inactive=true", headers=delete_headers).status_code == 403

        update_options = client.get(
            "/api/v1/plans/operation-options",
            params={"operation": "update", "q": plan_code},
            headers=update_headers,
        )
        assert update_options.status_code == 200, update_options.text
        assert update_options.json() == [{
            "id": plan_id,
            "code": plan_code,
            "name": "CI باقة العمليات",
            "is_active": True,
        }]

        edit_details = client.get(f"/api/v1/plans/{plan_id}/edit", headers=update_headers)
        assert edit_details.status_code == 200, edit_details.text
        assert edit_details.json()["code"] == plan_code
        assert "settings" in edit_details.json()

        changed = client.patch(
            f"/api/v1/plans/{plan_id}",
            headers=update_headers,
            json={"name": "CI باقة العمليات المعدلة"},
        )
        assert changed.status_code == 200, changed.text

        assert client.get(
            "/api/v1/plans/operation-options",
            params={"operation": "delete", "q": plan_code},
            headers=update_headers,
        ).status_code == 403
        assert client.get(f"/api/v1/plans/{plan_id}/edit", headers=delete_headers).status_code == 403

        delete_options = client.get(
            "/api/v1/plans/operation-options",
            params={"operation": "delete", "q": plan_code},
            headers=delete_headers,
        )
        assert delete_options.status_code == 200, delete_options.text
        assert delete_options.json()[0]["id"] == plan_id

        short_query = client.get(
            "/api/v1/plans/operation-options",
            params={"operation": "update", "q": "x"},
            headers=update_headers,
        )
        assert short_query.status_code == 422
    finally:
        cleanup = SessionLocal()
        plan = cleanup.query(Plan).filter_by(code=plan_code).first()
        if plan is None:
            plan = cleanup.query(Plan).filter_by(name="CI باقة العمليات المعدلة").first()
        if plan is not None:
            cleanup.delete(plan)
        cleanup.commit()
        cleanup.close()
        if update_role and update_name:
            _cleanup_role_user(update_role, update_name)
        if delete_role and delete_name:
            _cleanup_role_user(delete_role, delete_name)


def test_plan_delete_is_independent_and_blocks_active_or_referenced_plans(owner_client):
    client, owner_headers, _ = owner_client
    plan = client.post(
        "/api/v1/plans",
        headers=owner_headers,
        json={
            "code": "CI-DELETE-PLAN-" + secrets.token_hex(3),
            "name": "CI باقة الحذف",
            "price": "12.00",
        },
    )
    assert plan.status_code == 201, plan.text
    plan_id = plan.json()["id"]
    template_code = "ci-plan-reference-" + secrets.token_hex(4)

    viewer_role, viewer_name, _, viewer_headers = _create_role_user(
        client, owner_headers, ["plans.view"]
    )
    delete_role, delete_name, _, delete_headers = _create_role_user(
        client, owner_headers, ["plans.delete"]
    )
    try:
        assert client.get("/api/v1/plans?include_inactive=true", headers=viewer_headers).status_code == 200
        assert client.delete(f"/api/v1/plans/{plan_id}", headers=viewer_headers).status_code == 403
        assert client.get("/api/v1/plans?include_inactive=true", headers=delete_headers).status_code == 403
        assert client.delete(f"/api/v1/plans/{plan_id}", headers=delete_headers).status_code == 409

        deactivated = client.patch(
            f"/api/v1/plans/{plan_id}",
            headers=owner_headers,
            json={"is_active": False},
        )
        assert deactivated.status_code == 200, deactivated.text

        db = SessionLocal()
        db.add(CardTemplate(code=template_code, name="CI قالب مرتبط", plan_id=plan_id))
        db.commit()
        db.close()

        referenced = client.delete(f"/api/v1/plans/{plan_id}", headers=delete_headers)
        assert referenced.status_code == 409, referenced.text

        db = SessionLocal()
        template = db.query(CardTemplate).filter_by(code=template_code).first()
        if template is not None:
            db.delete(template)
            db.commit()
        db.close()

        deleted = client.delete(f"/api/v1/plans/{plan_id}", headers=delete_headers)
        assert deleted.status_code == 204, deleted.text
        remaining = client.get("/api/v1/plans?include_inactive=true", headers=owner_headers)
        assert all(item["id"] != plan_id for item in remaining.json())
    finally:
        db = SessionLocal()
        template = db.query(CardTemplate).filter_by(code=template_code).first()
        if template is not None:
            db.delete(template)
        db.commit()
        db.close()
        _cleanup_role_user(viewer_role, viewer_name)
        _cleanup_role_user(delete_role, delete_name)


def test_owner_cannot_disable_or_demote_self_and_admin_responses_hide_password_hash(owner_client):
    client, owner_headers, username = owner_client
    admins = client.get("/api/v1/admins", headers=owner_headers)
    assert admins.status_code == 200, admins.text
    owner = next(item for item in admins.json() if item["username"] == username)
    assert "password_hash" not in owner
    assert "password" not in owner

    disabled = client.patch(
        f"/api/v1/admins/{owner['id']}",
        headers=owner_headers,
        json={"is_active": False},
    )
    assert disabled.status_code == 400

    demoted = client.patch(
        f"/api/v1/admins/{owner['id']}",
        headers=owner_headers,
        json={"role_codes": ["manager"]},
    )
    assert demoted.status_code == 400

    identity = client.get("/api/v1/auth/me", headers=owner_headers)
    assert identity.status_code == 200
    assert "password_hash" not in identity.json()
    assert "password" not in identity.json()


def test_router_create_is_independent_from_view_and_never_returns_secrets(owner_client):
    client, owner_headers, _ = owner_client
    nas_identifier = "CI-ROUTER-CREATE-" + secrets.token_hex(4)
    radius_secret = "ci-router-radius-secret-" + secrets.token_hex(8)
    api_secret = "ci-router-api-secret-" + secrets.token_hex(8)
    role_code = username = None
    try:
        role_code, username, _, create_headers = _create_role_user(
            client, owner_headers, ["routers.create"]
        )
        created = client.post(
            "/api/v1/routers",
            headers=create_headers,
            json={
                "name": "CI Router Create",
                "nas_identifier": nas_identifier,
                "management_host": "192.0.2.88",
                "api_username": "ci-router-api",
                "api_secret": api_secret,
                "radius_secret": radius_secret,
            },
        )
        assert created.status_code == 201, created.text
        body = created.json()
        assert body["nas_identifier"] == nas_identifier
        for secret_field in ("api_secret", "api_secret_encrypted", "radius_secret", "radius_secret_encrypted"):
            assert secret_field not in body
        assert api_secret not in str(body)
        assert radius_secret not in str(body)
        assert client.get("/api/v1/routers?include_inactive=true", headers=create_headers).status_code == 403
        assert client.get(
            "/api/v1/routers/operation-options",
            params={"operation": "update", "q": nas_identifier},
            headers=create_headers,
        ).status_code == 403
    finally:
        _cleanup_router(client, owner_headers, nas_identifier)
        if role_code and username:
            _cleanup_role_user(role_code, username)


def test_router_update_is_independent_from_view_and_uses_safe_operation_options(owner_client):
    client, owner_headers, _ = owner_client
    nas_identifier = "CI-ROUTER-UPDATE-" + secrets.token_hex(4)
    role_code = username = None
    created = client.post(
        "/api/v1/routers",
        headers=owner_headers,
        json={
            "name": "CI Router Before Update",
            "nas_identifier": nas_identifier,
            "management_host": "192.0.2.89",
            "radius_secret": "ci-router-radius-secret-" + secrets.token_hex(8),
        },
    )
    assert created.status_code == 201, created.text
    router_id = created.json()["id"]
    try:
        role_code, username, _, update_headers = _create_role_user(
            client, owner_headers, ["routers.update"]
        )
        assert client.get("/api/v1/routers?include_inactive=true", headers=update_headers).status_code == 403
        options = client.get(
            "/api/v1/routers/operation-options",
            params={"operation": "update", "q": nas_identifier},
            headers=update_headers,
        )
        assert options.status_code == 200, options.text
        assert options.json() == [{
            "id": router_id,
            "name": "CI Router Before Update",
            "nas_identifier": nas_identifier,
            "is_active": True,
        }]
        edit = client.get(f"/api/v1/routers/{router_id}/edit", headers=update_headers)
        assert edit.status_code == 200, edit.text
        assert edit.json()["management_host"] == "192.0.2.89"
        assert "api_username" not in edit.json()
        for secret_field in ("api_secret", "api_secret_encrypted", "radius_secret", "radius_secret_encrypted"):
            assert secret_field not in edit.json()
        changed = client.patch(
            f"/api/v1/routers/{router_id}",
            headers=update_headers,
            json={"name": "CI Router Updated"},
        )
        assert changed.status_code == 200, changed.text
        assert changed.json()["name"] == "CI Router Updated"
        assert client.delete(f"/api/v1/routers/{router_id}", headers=update_headers).status_code == 403
        deactivated = client.patch(
            f"/api/v1/routers/{router_id}",
            headers=update_headers,
            json={"is_active": False},
        )
        assert deactivated.status_code == 200, deactivated.text
        assert deactivated.json()["is_active"] is False
        assert client.get(
            "/api/v1/routers/operation-options",
            params={"operation": "delete", "q": nas_identifier},
            headers=update_headers,
        ).status_code == 403
        assert client.get(
            "/api/v1/routers/operation-options",
            params={"operation": "update", "q": " x "},
            headers=update_headers,
        ).status_code == 422
    finally:
        _cleanup_router(client, owner_headers, nas_identifier)
        if role_code and username:
            _cleanup_role_user(role_code, username)


def test_router_delete_is_independent_and_preserves_active_or_referenced_routers(owner_client):
    client, owner_headers, _ = owner_client
    nas_identifier = "CI-ROUTER-DELETE-" + secrets.token_hex(4)
    created = client.post(
        "/api/v1/routers",
        headers=owner_headers,
        json={
            "name": "CI Router Delete",
            "nas_identifier": nas_identifier,
            "management_host": "192.0.2.77",
            "radius_secret": "ci-router-radius-secret-" + secrets.token_hex(6),
        },
    )
    assert created.status_code == 201, created.text
    router_id = created.json()["id"]

    viewer_role, viewer_name, _, viewer_headers = _create_role_user(
        client, owner_headers, ["routers.view"]
    )
    delete_role, delete_name, _, delete_headers = _create_role_user(
        client, owner_headers, ["routers.delete"]
    )
    sync_run_id = uuid4()
    try:
        assert client.get("/api/v1/routers", headers=viewer_headers).status_code == 200
        assert client.delete(f"/api/v1/routers/{router_id}", headers=viewer_headers).status_code == 403
        assert client.get("/api/v1/routers", headers=delete_headers).status_code == 403
        delete_options = client.get(
            "/api/v1/routers/operation-options",
            params={"operation": "delete", "q": nas_identifier},
            headers=delete_headers,
        )
        assert delete_options.status_code == 200, delete_options.text
        assert delete_options.json() == [{
            "id": router_id,
            "name": "CI Router Delete",
            "nas_identifier": nas_identifier,
            "is_active": True,
        }]
        assert client.get(
            "/api/v1/routers/operation-options",
            params={"operation": "update", "q": nas_identifier},
            headers=delete_headers,
        ).status_code == 403
        assert client.get(f"/api/v1/routers/{router_id}/edit", headers=delete_headers).status_code == 403
        assert client.patch(
            f"/api/v1/routers/{router_id}",
            headers=delete_headers,
            json={"name": "CI unauthorized update"},
        ).status_code == 403

        active_delete = client.delete(f"/api/v1/routers/{router_id}", headers=delete_headers)
        assert active_delete.status_code == 409, active_delete.text

        deactivated = client.patch(
            f"/api/v1/routers/{router_id}",
            headers=owner_headers,
            json={"is_active": False},
        )
        assert deactivated.status_code == 200, deactivated.text

        db = SessionLocal()
        db.add(
            UserManagerSyncRun(
                id=sync_run_id,
                router_id=router_id,
                run_type="preview",
                status="completed",
            )
        )
        db.commit()
        db.close()

        referenced_delete = client.delete(f"/api/v1/routers/{router_id}", headers=delete_headers)
        assert referenced_delete.status_code == 409, referenced_delete.text

        db = SessionLocal()
        assert db.get(UserManagerSyncRun, sync_run_id) is not None
        assert db.get(Router, router_id) is not None
        db.query(UserManagerSyncRun).filter(UserManagerSyncRun.id == sync_run_id).delete()
        db.commit()
        db.close()

        deleted = client.delete(f"/api/v1/routers/{router_id}", headers=delete_headers)
        assert deleted.status_code == 204, deleted.text

        db = SessionLocal()
        assert db.get(Router, router_id) is None
        db.close()
    finally:
        db = SessionLocal()
        db.query(UserManagerSyncRun).filter(UserManagerSyncRun.id == sync_run_id).delete()
        db.commit()
        db.close()
        remaining = client.get("/api/v1/routers?include_inactive=true", headers=owner_headers)
        if any(item["id"] == router_id for item in remaining.json()):
            client.patch(
                f"/api/v1/routers/{router_id}",
                headers=owner_headers,
                json={"is_active": False},
            )
            client.delete(f"/api/v1/routers/{router_id}", headers=owner_headers)
        _cleanup_role_user(viewer_role, viewer_name)
        _cleanup_role_user(delete_role, delete_name)


def test_stale_owner_request_is_rejected_after_concurrent_demotion(owner_client):
    _, _, _ = owner_client
    from fastapi import HTTPException

    from app.api.admins import create_admin, create_role, update_admin, update_role_permissions
    from app.api.deps import get_current_owner
    from app.models.auth import user_roles
    from app.schemas.admins import AdminRoleCreate, AdminUserCreate, AdminUserUpdate

    suffix = secrets.token_hex(5)
    caller_name = "ci_stale_owner_" + suffix
    target_name = "ci_target_owner_" + suffix

    db = SessionLocal()
    owner_role = db.query(Role).filter_by(code="owner").one()
    caller = AdminUser(
        username=caller_name,
        display_name="CI Stale Owner",
        password_hash="unused-test-hash",
        is_active=True,
        roles=[owner_role],
    )
    target = AdminUser(
        username=target_name,
        display_name="CI Target Owner",
        password_hash="unused-test-hash",
        is_active=True,
        roles=[owner_role],
    )
    db.add_all([caller, target])
    db.commit()
    caller_id, target_id = caller.id, target.id

    # Keep the caller's role collection loaded in this session, then simulate
    # another committed request demoting that account before this request runs.
    caller = db.get(AdminUser, caller_id)
    assert any(role.code == "owner" for role in caller.roles)
    concurrent = SessionLocal()
    concurrent.execute(
        user_roles.delete().where(
            user_roles.c.user_id == caller_id,
            user_roles.c.role_id == owner_role.id,
        )
    )
    concurrent.commit()
    concurrent.close()

    try:
        try:
            get_current_owner(caller, db)
            raise AssertionError("A demoted owner must be rejected by the owner dependency")
        except HTTPException as exc:
            assert exc.status_code == 403

        try:
            update_admin(
                target_id,
                AdminUserUpdate(role_codes=["manager"]),
                db,
                caller,
            )
            raise AssertionError("A stale owner request must be rejected")
        except HTTPException as exc:
            assert exc.status_code == 403

        # The same stale owner object must not authorize other privileged writes.
        stale_admin = AdminUserCreate(
            username="ci_stale_created_" + suffix,
            display_name="CI Stale Created",
            password="ci-stale-created-password-123",
            role_codes=["manager"],
        )
        stale_role = AdminRoleCreate(
            code="ci_stale_role_" + suffix,
            name="CI Stale Role",
        )
        for operation in (
            lambda: create_admin(stale_admin, db, caller),
            lambda: create_role(stale_role, db, caller),
            lambda: update_role_permissions("manager", ["cards.view"], db, caller),
        ):
            try:
                operation()
                raise AssertionError("A stale owner request must not mutate administrator access")
            except HTTPException as exc:
                assert exc.status_code == 403

        db.rollback()
        assert any(role.code == "owner" for role in db.get(AdminUser, target_id).roles)
    finally:
        db.rollback()
        db.close()
        cleanup = SessionLocal()
        for username in (caller_name, target_name):
            account = cleanup.query(AdminUser).filter_by(username=username).first()
            if account is not None:
                account.roles = []
                cleanup.delete(account)
        cleanup.commit()
        cleanup.close()



def test_point_of_sale_delete_is_scoped_and_preserves_other_admin_assignments(owner_client):
    client, owner_headers, _ = owner_client
    created = client.post(
        "/api/v1/points-of-sale",
        headers=owner_headers,
        json={"code": "CI-DELETE-POS-" + secrets.token_hex(4), "name": "CI نقطة حذف"},
    )
    outside = client.post(
        "/api/v1/points-of-sale",
        headers=owner_headers,
        json={"code": "CI-DELETE-OUT-" + secrets.token_hex(4), "name": "CI نقطة خارج النطاق"},
    )
    assert created.status_code == 201, created.text
    assert outside.status_code == 201, outside.text
    point_id = created.json()["id"]
    outside_id = outside.json()["id"]

    viewer_role, viewer_name, _, viewer_headers = _create_role_user(
        client, owner_headers, ["pos.view"], point_ids=[point_id]
    )
    delete_role, delete_name, _, delete_headers = _create_role_user(
        client, owner_headers, ["pos.delete"], point_ids=[point_id]
    )
    try:
        assert client.get("/api/v1/points-of-sale?include_inactive=true", headers=viewer_headers).status_code == 200
        assert client.delete(f"/api/v1/points-of-sale/{point_id}", headers=viewer_headers).status_code == 403
        assert client.get("/api/v1/points-of-sale?include_inactive=true", headers=delete_headers).status_code == 403
        assert client.delete(f"/api/v1/points-of-sale/{outside_id}", headers=delete_headers).status_code == 403

        active_delete = client.delete(f"/api/v1/points-of-sale/{point_id}", headers=delete_headers)
        assert active_delete.status_code == 409, active_delete.text

        stopped = client.patch(
            f"/api/v1/points-of-sale/{point_id}",
            headers=owner_headers,
            json={"is_active": False},
        )
        assert stopped.status_code == 200, stopped.text

        # Another employee assignment must keep the point from being deleted.
        assigned_delete = client.delete(f"/api/v1/points-of-sale/{point_id}", headers=delete_headers)
        assert assigned_delete.status_code == 409, assigned_delete.text
        assert "تخصيصات حسابات الإدارة" in assigned_delete.json()["detail"]

        db = SessionLocal()
        viewer = db.query(AdminUser).filter_by(username=viewer_name).one()
        viewer.point_of_sales = [item for item in viewer.point_of_sales if item.id != point_id]
        db.commit()
        db.close()

        # The caller's own assignment is part of the deleted point, not a foreign reference.
        deleted = client.delete(f"/api/v1/points-of-sale/{point_id}", headers=delete_headers)
        assert deleted.status_code == 204, deleted.text
        remaining = client.get("/api/v1/points-of-sale?include_inactive=true", headers=owner_headers)
        assert all(item["id"] != point_id for item in remaining.json())
    finally:
        _cleanup_role_user(viewer_role, viewer_name)
        _cleanup_role_user(delete_role, delete_name)
        for cleanup_point_id in (point_id, outside_id):
            db = SessionLocal()
            point = db.get(PointOfSale, cleanup_point_id)
            db.close()
            if point is not None:
                if point.is_active:
                    client.patch(
                        f"/api/v1/points-of-sale/{cleanup_point_id}",
                        headers=owner_headers,
                        json={"is_active": False},
                    )
                client.delete(f"/api/v1/points-of-sale/{cleanup_point_id}", headers=owner_headers)

def test_printing_create_and_reprint_do_not_require_credential_disclosure(owner_client):
    client, owner_headers, _ = owner_client
    suffix = secrets.token_hex(5)
    point_id = None
    plan_id = None
    template_code = "CI-PRINT-ONLY-" + suffix.upper()
    credential_card_id = None
    non_credential_card_id = None
    role_code = None
    username = None
    create_only_role_code = None
    create_only_username = None

    try:
        point = client.post(
            "/api/v1/points-of-sale",
            headers=owner_headers,
            json={"code": "CI-PRINT-ONLY-" + suffix.upper(), "name": "CI نقطة طباعة مستقلة"},
        )
        assert point.status_code == 201, point.text
        point_id = point.json()["id"]

        plan = client.post(
            "/api/v1/plans",
            headers=owner_headers,
            json={"code": "CI-PRINT-PLAN-" + suffix.upper(), "name": "CI باقة طباعة", "price": "10.00"},
        )
        assert plan.status_code == 201, plan.text
        plan_id = plan.json()["id"]

        template = client.post(
            "/api/v1/card-templates",
            headers=owner_headers,
            json={
                "code": template_code,
                "name": "CI قالب طباعة مستقل",
                "plan_id": plan_id,
                "width_mm": "90",
                "height_mm": "50",
                "background_color": "#ffffff",
                "text_color": "#173b2d",
                "layout": {},
            },
        )
        assert template.status_code == 201, template.text

        credential_card = client.post(
            "/api/v1/cards/single",
            headers=owner_headers,
            json={
                "plan_id": plan_id,
                "username": "CI_PRINT_CREDENTIAL_" + suffix.upper(),
                "card_type": "same_credentials",
                "template_code": template_code,
                "point_of_sale_id": point_id,
            },
        )
        assert credential_card.status_code == 201, credential_card.text
        credential_card_id = credential_card.json()["id"]

        non_credential_card = client.post(
            "/api/v1/cards/single",
            headers=owner_headers,
            json={
                "plan_id": plan_id,
                "username": "CI_PRINT_NC_" + suffix.upper(),
                "card_type": "same_credentials",
                "template_code": template_code,
                "point_of_sale_id": point_id,
            },
        )
        assert non_credential_card.status_code == 201, non_credential_card.text
        non_credential_card_id = non_credential_card.json()["id"]

        role_code, username, _, credential_headers = _create_role_user(
            client,
            owner_headers,
            ["printing.create", "printing.credentials"],
            point_ids=[point_id],
        )
        create_only_role_code, create_only_username, _, create_only_headers = _create_role_user(
            client,
            owner_headers,
            ["printing.create"],
            point_ids=[point_id],
        )

        identity = client.get("/api/v1/auth/me", headers=create_only_headers)
        assert identity.status_code == 200
        assert "printing.credentials" not in identity.json()["permissions"]
        assert "cards.view" not in identity.json()["permissions"]
        assert "pos.view" not in identity.json()["permissions"]
        assert "templates.view" not in identity.json()["permissions"]

        template_options = client.get(
            "/api/v1/card-templates/printing-options",
            headers=create_only_headers,
        )
        assert template_options.status_code == 200, template_options.text
        assert any(item["code"] == template_code for item in template_options.json())

        operation_options = client.get(
            "/api/v1/points-of-sale/operation-options?operation=printing.create",
            headers=create_only_headers,
        )
        assert operation_options.status_code == 200, operation_options.text
        assert [item["id"] for item in operation_options.json()] == [point_id]
        assert "phone" not in operation_options.json()[0]
        assert "debt_limit" not in operation_options.json()[0]

        resolved_without_credentials = client.post(
            "/api/v1/cards/print-selection/resolve",
            headers=create_only_headers,
            json={
                "identifiers": [non_credential_card.json()["username"]],
                "point_of_sale_id": point_id,
            },
        )
        assert resolved_without_credentials.status_code == 200, resolved_without_credentials.text
        assert resolved_without_credentials.json()["matched_count"] == 1
        selected = resolved_without_credentials.json()["items"][0]
        assert selected["id"] == non_credential_card_id
        assert "password" not in selected

        assert client.get("/api/v1/points-of-sale", headers=create_only_headers).status_code == 403
        assert client.get("/api/v1/cards", headers=create_only_headers).status_code == 403
        assert client.get("/api/v1/card-templates", headers=create_only_headers).status_code == 403

        printed_without_credentials = client.post(
            "/api/v1/print-jobs",
            headers=create_only_headers,
            json={
                "idempotency_key": "ci-print-no-credentials-" + suffix,
                "point_of_sale_id": point_id,
                "card_ids": [selected["id"]],
                "template_code": template_code,
                "is_reprint": False,
                "print_options": {"show_password": False},
            },
        )
        assert printed_without_credentials.status_code == 201, printed_without_credentials.text
        assert printed_without_credentials.json()["print_options"]["show_password"] is False
        assert printed_without_credentials.json()["items"][0]["password"] is None

        denied_password_disclosure = client.post(
            "/api/v1/print-jobs",
            headers=create_only_headers,
            json={
                "idempotency_key": "ci-print-denied-password-" + suffix,
                "point_of_sale_id": point_id,
                "card_ids": [selected["id"]],
                "template_code": template_code,
                "is_reprint": False,
                "print_options": {"show_password": True},
            },
        )
        assert denied_password_disclosure.status_code == 403

        updated_role = client.put(
            f"/api/v1/admins/roles/{create_only_role_code}/permissions",
            headers=owner_headers,
            json={"permission_codes": ["printing.create", "printing.reprint"]},
        )
        assert updated_role.status_code == 200, updated_role.text

        reprinted_without_credentials = client.post(
            "/api/v1/print-jobs",
            headers=create_only_headers,
            json={
                "idempotency_key": "ci-reprint-no-credentials-" + suffix,
                "point_of_sale_id": point_id,
                "card_ids": [selected["id"]],
                "template_code": template_code,
                "is_reprint": True,
                "print_options": {"show_password": False},
            },
        )
        assert reprinted_without_credentials.status_code == 201, reprinted_without_credentials.text
        assert reprinted_without_credentials.json()["items"][0]["password"] is None

        denied_reprint_disclosure = client.post(
            "/api/v1/print-jobs",
            headers=create_only_headers,
            json={
                "idempotency_key": "ci-reprint-denied-password-" + suffix,
                "point_of_sale_id": point_id,
                "card_ids": [selected["id"]],
                "template_code": template_code,
                "is_reprint": True,
                "print_options": {"show_password": True},
            },
        )
        assert denied_reprint_disclosure.status_code == 403

        credential_identity = client.get("/api/v1/auth/me", headers=credential_headers)
        assert credential_identity.status_code == 200
        assert "printing.credentials" in credential_identity.json()["permissions"]
        credential_options = client.get(
            "/api/v1/card-templates/printing-options",
            headers=credential_headers,
        )
        assert credential_options.status_code == 200, credential_options.text

        credential_selection = client.post(
            "/api/v1/cards/print-selection/resolve",
            headers=credential_headers,
            json={
                "identifiers": [credential_card.json()["username"]],
                "point_of_sale_id": point_id,
            },
        )
        assert credential_selection.status_code == 200, credential_selection.text
        credential_selected = credential_selection.json()["items"][0]
        printed_with_credentials = client.post(
            "/api/v1/print-jobs",
            headers=credential_headers,
            json={
                "idempotency_key": "ci-print-with-credentials-" + suffix,
                "point_of_sale_id": point_id,
                "card_ids": [credential_selected["id"]],
                "template_code": template_code,
                "is_reprint": False,
                "print_options": {"show_password": True},
            },
        )
        assert printed_with_credentials.status_code == 201, printed_with_credentials.text
        assert printed_with_credentials.json()["items"][0]["password"] == credential_card.json()["username"]

        assert client.get(
            f"/api/v1/print-jobs?point_of_sale_id={point_id}",
            headers=credential_headers,
        ).status_code == 403
    finally:
        if role_code and username:
            _cleanup_role_user(role_code, username)
        if create_only_role_code and create_only_username:
            _cleanup_role_user(create_only_role_code, create_only_username)
        cleanup = SessionLocal()
        if point_id is not None:
            job_ids = [
                row[0]
                for row in cleanup.query(PrintJob.id).filter(PrintJob.point_of_sale_id == point_id).all()
            ]
            if job_ids:
                cleanup.query(PrintJobItem).filter(PrintJobItem.print_job_id.in_(job_ids)).delete(synchronize_session=False)
            cleanup.query(PosInventoryMovement).filter(PosInventoryMovement.point_of_sale_id == point_id).delete(synchronize_session=False)
            cleanup.query(PosAccountEntry).filter(PosAccountEntry.point_of_sale_id == point_id).delete(synchronize_session=False)
            cleanup.query(PrintJob).filter(PrintJob.point_of_sale_id == point_id).delete(synchronize_session=False)
        for card_id in (credential_card_id, non_credential_card_id):
            if card_id is not None:
                cleanup.query(CardEvent).filter(CardEvent.card_id == card_id).delete(synchronize_session=False)
                cleanup.query(Card).filter(Card.id == card_id).delete(synchronize_session=False)
        if point_id is not None:
            cleanup.query(CardBatch).filter(CardBatch.point_of_sale_id == point_id).delete(synchronize_session=False)
        cleanup.query(CardTemplate).filter(CardTemplate.code == template_code).delete(synchronize_session=False)
        if plan_id is not None:
            cleanup.query(Plan).filter(Plan.id == plan_id).delete(synchronize_session=False)
        if point_id is not None:
            cleanup.query(PointOfSale).filter(PointOfSale.id == point_id).delete(synchronize_session=False)
        cleanup.commit()
        cleanup.close()

def test_printing_reprint_permission_is_separate_from_create_credentials_and_pos_scope(owner_client):
    client, owner_headers, _ = owner_client
    suffix = secrets.token_hex(5).upper()
    point_a_id = None
    point_b_id = None
    plan_id = None
    card_id = None
    role_code = None
    username = None

    try:
        point_a = client.post(
            "/api/v1/points-of-sale",
            headers=owner_headers,
            json={"code": "CI-RPR-A-" + suffix, "name": "CI نقطة إعادة الطباعة أ"},
        )
        assert point_a.status_code == 201, point_a.text
        point_a_id = point_a.json()["id"]

        point_b = client.post(
            "/api/v1/points-of-sale",
            headers=owner_headers,
            json={"code": "CI-RPR-B-" + suffix, "name": "CI نقطة إعادة الطباعة ب"},
        )
        assert point_b.status_code == 201, point_b.text
        point_b_id = point_b.json()["id"]

        plan = client.post(
            "/api/v1/plans",
            headers=owner_headers,
            json={
                "code": "CI-RPR-PLAN-" + suffix,
                "name": "CI باقة صلاحية إعادة الطباعة",
                "price": "10.00",
            },
        )
        assert plan.status_code == 201, plan.text
        plan_id = plan.json()["id"]

        created = client.post(
            "/api/v1/cards/single",
            headers=owner_headers,
            json={
                "plan_id": plan_id,
                "username": "CI_RPR_" + suffix,
                "card_type": "same_credentials",
            },
        )
        assert created.status_code == 201, created.text
        card_id = created.json()["id"]

        original = client.post(
            "/api/v1/print-jobs",
            headers=owner_headers,
            json={
                "idempotency_key": "ci-rpr-original-" + suffix,
                "point_of_sale_id": point_a_id,
                "card_ids": [card_id],
                "print_options": {"show_password": False},
            },
        )
        assert original.status_code == 201, original.text
        assert original.json()["is_reprint"] is False

        role_code, username, _, reprint_headers = _create_role_user(
            client,
            owner_headers,
            ["printing.reprint"],
            point_ids=[point_a_id],
        )
        identity = client.get("/api/v1/auth/me", headers=reprint_headers)
        assert identity.status_code == 200, identity.text
        assert identity.json()["permissions"] == ["printing.reprint"]
        assert "printing.create" not in identity.json()["permissions"]
        assert "printing.credentials" not in identity.json()["permissions"]
        assert "printing.view" not in identity.json()["permissions"]

        reprint_options = client.get(
            "/api/v1/print-jobs/reprint-options?limit=100",
            headers=reprint_headers,
        )
        assert reprint_options.status_code == 200, reprint_options.text
        assert len(reprint_options.json()) == 1
        option = reprint_options.json()[0]
        assert option["point_of_sale_id"] == point_a_id
        assert option["card_ids"] == [str(card_id)]
        assert option["print_options"]["show_password"] is False
        assert "cards" not in option
        assert "username" not in option
        assert "password" not in option

        outside_options = client.get(
            f"/api/v1/print-jobs/reprint-options?point_of_sale_id={point_b_id}",
            headers=reprint_headers,
        )
        assert outside_options.status_code == 403

        denied_original = client.post(
            "/api/v1/print-jobs",
            headers=reprint_headers,
            json={
                "idempotency_key": "ci-rpr-create-denied-" + suffix,
                "point_of_sale_id": point_a_id,
                "card_ids": [card_id],
                "print_options": {"show_password": False},
            },
        )
        assert denied_original.status_code == 403

        denied_outside_scope = client.post(
            "/api/v1/print-jobs",
            headers=reprint_headers,
            json={
                "idempotency_key": "ci-rpr-outside-" + suffix,
                "point_of_sale_id": point_b_id,
                "card_ids": [card_id],
                "is_reprint": True,
                "print_options": {"show_password": False},
            },
        )
        assert denied_outside_scope.status_code == 403

        denied_credentials = client.post(
            "/api/v1/print-jobs",
            headers=reprint_headers,
            json={
                "idempotency_key": "ci-rpr-credentials-denied-" + suffix,
                "point_of_sale_id": point_a_id,
                "card_ids": [card_id],
                "is_reprint": True,
                "print_options": {"show_password": True},
            },
        )
        assert denied_credentials.status_code == 403

        history_without_view = client.get(
            f"/api/v1/print-jobs?point_of_sale_id={point_a_id}",
            headers=reprint_headers,
        )
        assert history_without_view.status_code == 403

        reprinted = client.post(
            "/api/v1/print-jobs",
            headers=reprint_headers,
            json={
                "idempotency_key": "ci-rpr-allowed-" + suffix,
                "point_of_sale_id": point_a_id,
                "card_ids": [card_id],
                "is_reprint": True,
                "print_options": {"show_password": False},
            },
        )
        assert reprinted.status_code == 201, reprinted.text
        assert reprinted.json()["is_reprint"] is True
        assert reprinted.json()["total_amount"] == "0.00"
        assert reprinted.json()["items"][0]["password"] is None
        refreshed_options = client.get(
            "/api/v1/print-jobs/reprint-options?limit=100",
            headers=reprint_headers,
        )
        assert refreshed_options.status_code == 200, refreshed_options.text
        assert len(refreshed_options.json()) == 1
        assert refreshed_options.json()[0]["id"] == option["id"]
    finally:
        if role_code and username:
            _cleanup_role_user(role_code, username)
        cleanup = SessionLocal()
        point_ids = [value for value in (point_a_id, point_b_id) if value is not None]
        if point_ids:
            job_ids = [
                row[0]
                for row in cleanup.query(PrintJob.id)
                .filter(PrintJob.point_of_sale_id.in_(point_ids))
                .all()
            ]
            if job_ids:
                cleanup.query(PrintJobItem).filter(
                    PrintJobItem.print_job_id.in_(job_ids)
                ).delete(synchronize_session=False)
            cleanup.query(PosInventoryMovement).filter(
                PosInventoryMovement.point_of_sale_id.in_(point_ids)
            ).delete(synchronize_session=False)
            cleanup.query(PosAccountEntry).filter(
                PosAccountEntry.point_of_sale_id.in_(point_ids)
            ).delete(synchronize_session=False)
            cleanup.query(PrintJob).filter(
                PrintJob.point_of_sale_id.in_(point_ids)
            ).delete(synchronize_session=False)
        if card_id is not None:
            cleanup.query(CardEvent).filter(CardEvent.card_id == card_id).delete(
                synchronize_session=False
            )
            cleanup.query(Card).filter(Card.id == card_id).delete(
                synchronize_session=False
            )
        if plan_id is not None:
            # A single-card creation may create an unassigned batch for its plan.
            # Remove only that test-owned batch after its card and print records.
            cleanup.query(CardBatch).filter(CardBatch.plan_id == plan_id).delete(
                synchronize_session=False
            )
            cleanup.query(Plan).filter(Plan.id == plan_id).delete(
                synchronize_session=False
            )
        if point_ids:
            cleanup.query(PointOfSale).filter(PointOfSale.id.in_(point_ids)).delete(
                synchronize_session=False
            )
        cleanup.commit()
        cleanup.close()


def test_pos_create_cannot_set_owner_only_settings(owner_client):
    client, owner_headers, _ = owner_client
    role_code, username, _, staff_headers = _create_role_user(
        client, owner_headers, ["pos.create"]
    )
    try:
        denied = client.post(
            "/api/v1/points-of-sale",
            headers=staff_headers,
            json={
                "code": "CI-POS-PRIV-" + secrets.token_hex(3),
                "name": "CI نقطة إعدادات محمية",
                "debt_limit": "500.00",
            },
        )
        assert denied.status_code == 403, denied.text
        assert "debt_limit" not in denied.text
    finally:
        _cleanup_role_user(role_code, username)


def test_card_status_update_response_excludes_sensitive_fields():
    allowed_fields = {"id", "username", "serial_number", "status"}
    assert set(CardStatusUpdateResponse.model_fields) == allowed_fields
    payload = CardStatusUpdateResponse(
        id=uuid4(),
        username="SAFE_USER",
        serial_number="SAFE_SERIAL",
        status="suspended",
    ).model_dump()
    assert set(payload) == allowed_fields
    assert not {"password", "credential_ciphertext", "plan_snapshot", "used_seconds", "upload_bytes", "download_bytes"}.intersection(payload)


def test_card_cancel_is_blocked_for_point_of_sale_batches():
    from types import SimpleNamespace
    from app.api.cards import _card_cancel_block_reason

    class BatchQuery:
        def __init__(self, batch):
            self.batch = batch

        def filter(self, *_args):
            return self

        def first(self):
            return self.batch

    class FakeDB:
        def __init__(self, batch):
            self.batch = batch

        def query(self, model):
            assert model is CardBatch
            return BatchQuery(self.batch)

    base = {
        "status": "generated",
        "first_used_at": None,
        "assigned_pos_id": None,
        "batch_id": uuid4(),
    }
    unassigned_batch = SimpleNamespace(point_of_sale_id=None)
    pos_batch = SimpleNamespace(point_of_sale_id=uuid4())

    assert _card_cancel_block_reason(SimpleNamespace(**base), FakeDB(unassigned_batch)) is None
    assert _card_cancel_block_reason(SimpleNamespace(**base), FakeDB(pos_batch)) is not None
    assert _card_cancel_block_reason(SimpleNamespace(**base), FakeDB(None)) is not None
