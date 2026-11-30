"""Firestore-backed teacher allow-list and authorization decisions."""

import hashlib
import re

from firebase_admin import firestore

from auth import AuthenticationError, Identity, admin_email
from firebase_client import get_firestore_client


COLLECTION = "teacher_permissions"
DEFAULT_SCHOOL_ID = "default"
EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


def normalize_email(email):
    value = str(email).strip().casefold()
    if not EMAIL_RE.fullmatch(value):
        raise ValueError("올바른 이메일 주소를 입력하세요.")
    return value


def _document_id(email):
    return hashlib.sha256(email.encode("utf-8")).hexdigest()


def _reference(email):
    return get_firestore_client().collection(COLLECTION).document(_document_id(email))


def authorize(identity):
    configured_admin = admin_email()
    if configured_admin and identity.email == configured_admin:
        return {"role": "super_admin", "email": identity.email, "uid": identity.uid,
                "school_id": None, "active": True}
    snapshot = _reference(identity.email).get()
    permission = snapshot.to_dict() if snapshot.exists else None
    if not permission or permission.get("active") is not True:
        raise AuthenticationError("승인된 교사 계정이 아니거나 권한이 비활성화되었습니다.")
    school_id = str(permission.get("school_id", "")).strip()
    if not school_id:
        raise AuthenticationError("교사 계정에 학교 정보가 없습니다.")
    role = "admin" if permission.get("role") == "admin" else "teacher"
    return {"role": role, "email": identity.email, "uid": identity.uid,
            "school_id": school_id, "active": True}


def list_teachers(actor):
    actor = require_manager(actor)
    values = [{
        "id": "super-admin", "email": admin_email(), "role": "super_admin", "active": True,
    }]
    for snapshot in get_firestore_client().collection(COLLECTION).stream():
        data = snapshot.to_dict() or {}
        email = str(data.get("email", "")).strip().casefold()
        if not email or email == admin_email():
            continue
        if actor["role"] == "super_admin" or data.get("school_id") == actor.get("school_id"):
            values.append({
                "id": snapshot.id,
                "email": email,
                "role": "admin" if data.get("role") == "admin" else "teacher",
                "active": data.get("active") is True,
            })
    order = {"super_admin": 0, "admin": 1, "teacher": 2}
    return sorted(values, key=lambda item: (order[item["role"]], item["email"]))


def operational_school_id():
    client = get_firestore_client()
    documents = [
        snapshot.to_dict()
        for collection in (COLLECTION, "practices")
        for snapshot in client.collection(collection).stream()
        if snapshot.to_dict()
    ]
    school_ids = {
        str(document["school_id"]).strip()
        for document in documents
        if document.get("school_id") is not None and str(document["school_id"]).strip()
    }
    if len(school_ids) > 1:
        raise ValueError("운영 데이터에 학교 식별자가 여러 개 있어 자동 등록할 수 없습니다.")
    return next(iter(school_ids), DEFAULT_SCHOOL_ID)


def add_teacher(actor, email):
    actor = require_manager(actor)
    email = normalize_email(email)
    if email == admin_email():
        raise ValueError("관리자는 설정으로 보호되며 교사 목록에 등록할 필요가 없습니다.")
    reference = _reference(email)
    if reference.get().exists:
        raise ValueError("이미 등록된 이메일입니다.")
    school_id = (operational_school_id() if actor["role"] == "super_admin"
                 else actor["school_id"])
    reference.create({"email": email, "school_id": school_id, "role": "teacher", "active": True,
                      "created_at": firestore.SERVER_TIMESTAMP,
                      "created_by": actor["email"]})


def set_teacher_active(actor, email, active):
    actor = require_manager(actor)
    email = normalize_email(email)
    if email == admin_email():
        raise ValueError("설정된 관리자 권한은 비활성화할 수 없습니다.")
    _mutate_teacher(actor, email, {"active": bool(active)})


def delete_teacher(actor, email):
    actor = require_manager(actor)
    email = normalize_email(email)
    if email == admin_email():
        raise ValueError("설정된 관리자 권한은 삭제할 수 없습니다.")
    _mutate_teacher(actor, email, delete=True)


def set_teacher_role(actor, email, role):
    actor = require_manager(actor)
    email = normalize_email(email)
    if email == admin_email():
        raise ValueError("최고 관리자 권한은 변경할 수 없습니다.")
    if email == actor["email"]:
        raise ValueError("자신의 관리자 권한은 변경할 수 없습니다.")
    if role not in {"teacher", "admin"}:
        raise ValueError("올바른 교사 권한을 선택해 주세요.")
    _mutate_teacher(actor, email, {"role": role})


def _require_manageable_teacher(actor, email, target):
    if actor["role"] == "super_admin":
        return
    if email == actor["email"] or target.get("school_id") != actor.get("school_id"):
        raise AuthenticationError("같은 학교의 다른 교사만 관리할 수 있습니다.")


def _mutate_teacher(actor, email, changes=None, delete=False):
    client = get_firestore_client()
    target_reference = _reference(email)

    @firestore.transactional
    def mutate(transaction):
        if actor["role"] != "super_admin":
            actor_snapshot = _reference(actor["email"]).get(transaction=transaction)
            actor_data = actor_snapshot.to_dict() if actor_snapshot.exists else None
            if (not actor_data or actor_data.get("active") is not True
                    or actor_data.get("role") != "admin"
                    or actor_data.get("school_id") != actor.get("school_id")):
                raise AuthenticationError("공동 관리자 권한이 변경되었습니다.")
        target_snapshot = target_reference.get(transaction=transaction)
        if not target_snapshot.exists:
            raise ValueError("등록된 교사를 찾을 수 없습니다.")
        _require_manageable_teacher(actor, email, target_snapshot.to_dict() or {})
        if delete:
            transaction.delete(target_reference)
        else:
            transaction.update(target_reference, {
                **(changes or {}), "updated_at": firestore.SERVER_TIMESTAMP,
            })

    mutate(client.transaction())


def _current_actor(actor):
    if not actor or not actor.get("uid") or not actor.get("email"):
        raise AuthenticationError("관리자 권한이 필요합니다.")
    return authorize(Identity(actor["uid"], actor["email"]))


def require_manager(actor):
    current = _current_actor(actor)
    if current.get("role") not in {"super_admin", "admin"}:
        raise AuthenticationError("관리자 권한이 필요합니다.")
    return current


def require_super_admin(actor):
    current = _current_actor(actor)
    if current.get("role") != "super_admin":
        raise AuthenticationError("최고 관리자 권한이 필요합니다.")
    return current


def require_admin(actor):
    return require_super_admin(actor)

