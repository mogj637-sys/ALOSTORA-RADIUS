import secrets

from app.db.session import SessionLocal
from app.models.auth import AdminUser, Role
from app.models.core import CardTemplate, Plan


def _create_template_permission_user(client, owner_headers, permissions):
    suffix = secrets.token_hex(4)
    role_code = "ci_template_" + suffix
    username = "ci_template_" + suffix
    password = "ci-template-user-password-123"
    role = client.post(
        "/api/v1/admins/roles",
        headers=owner_headers,
        json={"code": role_code, "name": "CI صلاحيات القوالب"},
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
            "display_name": "CI صلاحيات القوالب",
            "password": password,
            "role_codes": [role_code],
        },
    )
    assert created.status_code == 201, created.text
    login = client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password},
    )
    assert login.status_code == 200, login.text
    return role_code, username, {"Authorization": f"Bearer {login.json()['access_token']}"}


def _cleanup_template_permission_user(role_code, username):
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


def test_template_operations_are_independent_from_template_and_plan_views(owner_client):
    client, owner_headers, _ = owner_client
    suffix = secrets.token_hex(4)
    plan_id = None
    template_id = None
    users = []

    plan = client.post(
        "/api/v1/plans",
        headers=owner_headers,
        json={"code": "CI-TEMPLATE-PLAN-" + suffix, "name": "CI باقة خيارات القوالب", "price": "13.00"},
    )
    assert plan.status_code == 201, plan.text
    plan_id = plan.json()["id"]
    defaults_db = SessionLocal()
    original_default_ids = [
        row[0]
        for row in defaults_db.query(CardTemplate.id)
        .filter(CardTemplate.is_default.is_(True))
        .all()
    ]
    defaults_db.close()

    try:
        for permissions in (["templates.create"], ["templates.update"], ["templates.delete"], ["templates.view"]):
            users.append(_create_template_permission_user(client, owner_headers, permissions))

        create_role, create_name, create_headers = users[0]
        update_role, update_name, update_headers = users[1]
        delete_role, delete_name, delete_headers = users[2]
        view_role, view_name, view_headers = users[3]

        creation_options = client.get("/api/v1/card-templates/creation-options", headers=create_headers)
        assert creation_options.status_code == 200, creation_options.text
        assert any(item["id"] == plan_id for item in creation_options.json())
        assert all(set(item) == {
            "id", "code", "name", "price", "data_limit_bytes",
            "session_time_limit_seconds", "validity_period_seconds",
        } for item in creation_options.json())
        assert client.get("/api/v1/plans?include_inactive=true", headers=create_headers).status_code == 403
        assert client.get("/api/v1/card-templates", headers=create_headers).status_code == 403
        assert client.get("/api/v1/card-templates/operation-options?operation=update&q=CI-TEMPLATE", headers=create_headers).status_code == 403

        created = client.post(
            "/api/v1/card-templates",
            headers=create_headers,
            json={"code": "CI-TEMPLATE-" + suffix, "name": "CI قالب صلاحيات مستقلة", "plan_id": plan_id},
        )
        assert created.status_code == 201, created.text
        template_id = created.json()["id"]

        update_options = client.get(
            f"/api/v1/card-templates/operation-options?operation=update&q=CI-TEMPLATE-{suffix}",
            headers=update_headers,
        )
        assert update_options.status_code == 200, update_options.text
        assert len(update_options.json()) == 1
        assert set(update_options.json()[0]) == {"id", "code", "name", "is_default"}
        assert update_options.json()[0]["id"] == template_id
        assert client.get("/api/v1/card-templates", headers=update_headers).status_code == 403
        assert client.get(
            f"/api/v1/card-templates/operation-options?operation=delete&q=CI-TEMPLATE-{suffix}",
            headers=update_headers,
        ).status_code == 403

        edit = client.get(f"/api/v1/card-templates/{template_id}/edit", headers=update_headers)
        assert edit.status_code == 200, edit.text
        assert edit.json()["layout"] == {}
        assert "password" not in edit.json()
        assert "api_secret" not in edit.json()

        updated = client.patch(
            f"/api/v1/card-templates/{template_id}",
            headers=update_headers,
            json={"name": "CI قالب تم تعديله"},
        )
        assert updated.status_code == 200, updated.text
        assert client.delete(f"/api/v1/card-templates/{template_id}", headers=update_headers).status_code == 403

        delete_options = client.get(
            f"/api/v1/card-templates/operation-options?operation=delete&q=CI-TEMPLATE-{suffix}",
            headers=delete_headers,
        )
        assert delete_options.status_code == 200, delete_options.text
        assert len(delete_options.json()) == 1
        assert client.get("/api/v1/card-templates", headers=delete_headers).status_code == 403
        assert client.get(f"/api/v1/card-templates/{template_id}/edit", headers=delete_headers).status_code == 403
        assert client.get("/api/v1/card-templates/creation-options", headers=delete_headers).status_code == 403
        assert client.patch(
            f"/api/v1/card-templates/{template_id}",
            headers=delete_headers,
            json={"name": "CI تجاوز غير مسموح"},
        ).status_code == 403

        assert client.get("/api/v1/card-templates", headers=view_headers).status_code == 200
        assert client.post(
            "/api/v1/card-templates",
            headers=view_headers,
            json={"code": "CI-VIEW-ONLY-" + suffix, "name": "CI عرض فقط", "plan_id": plan_id},
        ).status_code == 403
        assert client.patch(
            f"/api/v1/card-templates/{template_id}",
            headers=view_headers,
            json={"name": "CI تعديل غير مسموح"},
        ).status_code == 403
        assert client.delete(f"/api/v1/card-templates/{template_id}", headers=view_headers).status_code == 403

        defaulted = client.patch(
            f"/api/v1/card-templates/{template_id}",
            headers=owner_headers,
            json={"is_default": True},
        )
        assert defaulted.status_code == 200, defaulted.text
        assert client.delete(f"/api/v1/card-templates/{template_id}", headers=delete_headers).status_code == 409
        unset_default = client.patch(
            f"/api/v1/card-templates/{template_id}",
            headers=owner_headers,
            json={"is_default": False},
        )
        assert unset_default.status_code == 200, unset_default.text
        deleted = client.delete(f"/api/v1/card-templates/{template_id}", headers=delete_headers)
        assert deleted.status_code == 204, deleted.text
        assert client.get(f"/api/v1/card-templates/{template_id}/edit", headers=update_headers).status_code == 404
        assert client.get(
            f"/api/v1/card-templates/operation-options?operation=delete&q=CI-TEMPLATE-{suffix}",
            headers=delete_headers,
        ).json() == []
    finally:
        for role_code, username, _headers in users:
            _cleanup_template_permission_user(role_code, username)
        db = SessionLocal()
        if template_id is not None:
            db.query(CardTemplate).filter(CardTemplate.id == template_id).delete(synchronize_session=False)
        if plan_id is not None:
            db.query(Plan).filter(Plan.id == plan_id).delete(synchronize_session=False)
        for item in db.query(CardTemplate).filter(CardTemplate.is_default.is_(True)).all():
            item.is_default = False
        if original_default_ids:
            for item in db.query(CardTemplate).filter(CardTemplate.id.in_(original_default_ids)).all():
                item.is_default = True
        db.commit()
        db.close()
