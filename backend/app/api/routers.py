from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from datetime import datetime, timezone
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, require_permission
from app.db.session import get_db
from app.models.auth import AdminUser
from app.models.core import RadiusSession, Router
from app.models.user_manager import UserManagerCardSource, UserManagerSyncRun
from app.services.audit import record_audit
from app.services.permissions import has_permission
from app.schemas.routers import RouterCreate, RouterEditResponse, RouterOperationOption, RouterResponse, RouterUpdate
from app.services.router_secrets import (
    RouterSecretEncryptionNotConfigured,
    encrypt_router_secret,
)
from app.services.router_secrets import decrypt_router_secret
from app.services.routeros_probe import RouterConnectionError, probe_routeros_system

router = APIRouter(
    prefix="/api/v1/routers",
    tags=["routers"],
)


def _encrypt(value: str) -> str:
    try:
        return encrypt_router_secret(value)
    except RouterSecretEncryptionNotConfigured as exc:
        raise HTTPException(status_code=503, detail=str(exc))


def require_router_operation(
    operation: Literal["update", "delete"] = Query(...),
    user: AdminUser = Depends(get_current_user),
) -> AdminUser:
    permission_code = "routers." + operation
    if not has_permission(user, permission_code):
        raise HTTPException(status_code=403, detail=f"ليست لديك صلاحية تنفيذ هذه العملية ({permission_code})")
    return user


@router.get("/operation-options", response_model=list[RouterOperationOption])
def router_operation_options(
    q: str = Query(..., min_length=2, max_length=120),
    db: Session = Depends(get_db),
    _user: AdminUser = Depends(require_router_operation),
):
    normalized = q.strip()
    if len(normalized) < 2:
        raise HTTPException(status_code=422, detail="أدخل حرفين على الأقل للبحث عن الراوتر")
    pattern = "%" + normalized + "%"
    rows = (
        db.query(Router.id, Router.name, Router.nas_identifier, Router.is_active)
        .filter(or_(Router.name.ilike(pattern), Router.nas_identifier.ilike(pattern)))
        .order_by(Router.id.desc())
        .limit(20)
        .all()
    )
    return [{"id": row.id, "name": row.name, "nas_identifier": row.nas_identifier, "is_active": row.is_active} for row in rows]

@router.get("", response_model=list[RouterResponse], dependencies=[Depends(require_permission("routers.view"))])
def list_routers(include_inactive: bool = False, db: Session = Depends(get_db)):
    query = db.query(Router)
    if not include_inactive:
        query = query.filter(Router.is_active.is_(True))
    return query.order_by(Router.id.desc()).all()


@router.get("/{router_id}/edit", response_model=RouterEditResponse, dependencies=[Depends(require_permission("routers.update"))])
def get_router_for_edit(router_id: int, db: Session = Depends(get_db)):
    item = (
        db.query(Router.id, Router.name, Router.nas_identifier, Router.management_host, Router.radius_client_address, Router.api_port, Router.routeros_version, Router.is_active)
        .filter(Router.id == router_id)
        .first()
    )
    if item is None:
        raise HTTPException(status_code=404, detail="الراوتر غير موجود")
    return {
        "id": item.id,
        "name": item.name,
        "nas_identifier": item.nas_identifier,
        "management_host": item.management_host,
        "radius_client_address": item.radius_client_address,
        "api_port": item.api_port,
        "routeros_version": item.routeros_version,
        "is_active": item.is_active,
    }

@router.post("/{router_id}/test-connection", dependencies=[Depends(require_permission("routers.update"))])
def test_router_connection(
    router_id: int,
    db: Session = Depends(get_db),
    user: AdminUser = Depends(require_permission("routers.update")),
):
    """Read basic RouterOS metadata only; never changes router configuration."""
    item = db.get(Router, router_id)
    if item is None:
        raise HTTPException(status_code=404, detail="الراوتر غير موجود")
    if not item.is_active:
        raise HTTPException(status_code=409, detail="الراوتر غير نشط")
    if not item.api_username or not item.api_secret_encrypted:
        raise HTTPException(status_code=409, detail="بيانات RouterOS API غير محفوظة لهذا الراوتر")
    try:
        password = decrypt_router_secret(item.api_secret_encrypted)
        result = probe_routeros_system(
            host=item.management_host,
            port=item.api_port,
            username=item.api_username,
            password=password,
        )
    except RouterSecretEncryptionNotConfigured as exc:
        raise HTTPException(status_code=503, detail="مفتاح تشفير أسرار الراوتر غير مضبوط") from exc
    except ValueError as exc:
        raise HTTPException(status_code=503, detail="تعذر فك تشفير بيانات API المحفوظة") from exc
    except RouterConnectionError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    item.last_seen_at = datetime.now(timezone.utc)
    if result.get("version"):
        item.routeros_version = result["version"][:30]
    record_audit(
        db,
        user,
        "router.connection_tested",
        "router",
        f"فحص اتصال RouterOS API للراوتر {item.name}",
        entity_id=item.id,
        details={"version": result.get("version"), "secure": result.get("secure"), "identity": result.get("identity")},
    )
    db.commit()
    db.refresh(item)
    return {"router_id": item.id, "router_name": item.name, "last_seen_at": item.last_seen_at, **result, "read_only": True}


@router.post("", response_model=RouterResponse, status_code=status.HTTP_201_CREATED, dependencies=[Depends(require_permission("routers.create"))])
def create_router(payload: RouterCreate, db: Session = Depends(get_db), user: AdminUser = Depends(require_permission("routers.create"))):
    values = payload.model_dump(exclude={"api_secret", "radius_secret"})
    values["radius_secret_encrypted"] = _encrypt(payload.radius_secret)
    values["api_secret_encrypted"] = _encrypt(payload.api_secret) if payload.api_secret else None
    item = Router(**values)
    db.add(item)
    try:
        db.flush()
        record_audit(db, user, "router.created", "router", f"إضافة راوتر {item.name}", entity_id=item.id, details={"nas_identifier": item.nas_identifier, "management_host": item.management_host})
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="معرّف NAS مستخدم في راوتر آخر")
    db.refresh(item)
    return item

 
 
@router.delete("/{router_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(require_permission("routers.delete"))])
def delete_router(
    router_id: int,
    db: Session = Depends(get_db),
    user: AdminUser = Depends(require_permission("routers.delete")),
):
    item = db.query(Router).filter(Router.id == router_id).with_for_update().first()
    if item is None:
        raise HTTPException(status_code=404, detail="الراوتر غير موجود")
    if item.is_active:
        raise HTTPException(status_code=409, detail="أوقف الراوتر أولاً قبل حذفه")

    references = []
    if db.query(RadiusSession.id).filter(RadiusSession.router_id == item.id).first() is not None:
        references.append("جلسات RADIUS")
    if db.query(UserManagerSyncRun.id).filter(UserManagerSyncRun.router_id == item.id).first() is not None:
        references.append("سجل عمليات User Manager")
    if db.query(UserManagerCardSource.id).filter(UserManagerCardSource.router_id == item.id).first() is not None:
        references.append("روابط سجلات User Manager")

    if references:
        raise HTTPException(
            status_code=409,
            detail="لا يمكن حذف الراوتر لارتباطه بسجلات محفوظة: " + "، ".join(references),
        )

    record_audit(
        db,
        user,
        "router.deleted",
        "router",
        f"حذف الراوتر {item.name}",
        entity_id=item.id,
        details={"nas_identifier": item.nas_identifier, "management_host": item.management_host},
    )
    db.delete(item)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="لا يمكن حذف الراوتر لارتباطه بسجلات أخرى")
    return None


@router.patch("/{router_id}", response_model=RouterResponse, dependencies=[Depends(require_permission("routers.update"))])
def update_router(router_id: int, payload: RouterUpdate, db: Session = Depends(get_db), user: AdminUser = Depends(require_permission("routers.update"))):
    item = db.get(Router, router_id)
    if item is None:
        raise HTTPException(status_code=404, detail="الراوتر غير موجود")

    changes = payload.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(status_code=422, detail="يجب إرسال حقل واحد على الأقل")
    safe_changes = {key: value for key, value in changes.items() if key not in {"radius_secret", "api_secret"}}
    if "radius_secret" in changes:
        changes["radius_secret_encrypted"] = _encrypt(changes.pop("radius_secret"))
    if "api_secret" in changes:
        value = changes.pop("api_secret")
        changes["api_secret_encrypted"] = _encrypt(value) if value is not None else None
    for field, value in changes.items():
        setattr(item, field, value)
    record_audit(db, user, "router.updated", "router", f"تعديل راوتر {item.name}", entity_id=item.id, details={"changed_fields": list(safe_changes.keys()), "secrets_changed": ("radius_secret" in payload.model_fields_set or "api_secret" in payload.model_fields_set)})
    db.commit()
    db.refresh(item)
    return item
