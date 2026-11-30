"""Preview or apply the legacy Firestore school_id migration."""

import argparse

from firebase_admin import firestore

from firebase_client import get_firestore_client
from teacher_permissions import COLLECTION, operational_school_id


COLLECTIONS = (COLLECTION, "practices")


def missing_documents(client):
    return [
        (collection, snapshot.id)
        for collection in COLLECTIONS
        for snapshot in client.collection(collection).stream()
        if not str((snapshot.to_dict() or {}).get("school_id") or "").strip()
    ]


def apply_if_missing(client, collection, document_id, school_id):
    reference = client.collection(collection).document(document_id)

    @firestore.transactional
    def update(transaction):
        snapshot = reference.get(transaction=transaction)
        data = snapshot.to_dict() or {}
        if snapshot.exists and not str(data.get("school_id") or "").strip():
            transaction.update(reference, {"school_id": school_id})
            return True
        return False

    return update(client.transaction())


def main():
    parser = argparse.ArgumentParser(
        description="학교 식별자가 비어 있는 교사 권한과 실습만 보완합니다."
    )
    parser.add_argument("--apply", action="store_true", help="미지정 시 dry-run만 수행")
    args = parser.parse_args()

    client = get_firestore_client()
    school_id = operational_school_id()
    targets = missing_documents(client)
    mode = "APPLY" if args.apply else "DRY-RUN"
    print(f"[{mode}] school_id={school_id!r}, targets={len(targets)}")
    for collection, document_id in targets:
        print(f"- {collection}/{document_id}: school_id -> {school_id!r}")
    if not args.apply:
        print("변경하지 않았습니다. 검토 후 --apply를 추가해 실행하세요.")
        return

    changed = sum(
        apply_if_missing(client, collection, document_id, school_id)
        for collection, document_id in targets
    )
    print(f"변경 완료: {changed}개 (실행 중 값이 생긴 문서는 건너뜀)")


if __name__ == "__main__":
    main()
