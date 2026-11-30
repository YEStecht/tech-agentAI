"""Isolated authentication and authorization tests; no live Firebase is used."""

import os
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import auth
import secure_database
import teacher_permissions
from auth import AuthenticationError, Identity


class AuthenticationTest(unittest.TestCase):
    def test_firebase_component_keeps_original_logout_protocol(self):
        source = (Path(__file__).parent / "firebase_auth_frontend" / "index.html").read_text(
            encoding="utf-8"
        )
        self.assertIn("if(args.logout && !lastLogout)", source)
        self.assertIn("await performLogout()", source)
        self.assertNotIn("signed_out", source)

    def test_verified_firebase_token_is_accepted(self):
        claims = {"uid": "uid-1", "email": "Teacher@Example.com", "email_verified": True}
        with patch.object(auth.firebase_auth, "verify_id_token", return_value=claims), \
             patch.object(auth, "get_firebase_app"):
            self.assertEqual(
                Identity("uid-1", "teacher@example.com"), auth.verify_id_token("token")
            )

    def test_missing_forged_expired_and_unverified_tokens_are_rejected(self):
        with self.assertRaises(AuthenticationError):
            auth.verify_id_token("")
        errors = [
            ValueError("forged"),
            auth.firebase_auth.ExpiredIdTokenError("expired", None),
        ]
        for error in errors:
            with self.subTest(error=type(error).__name__), \
                 patch.object(auth.firebase_auth, "verify_id_token", side_effect=error), \
                 patch.object(auth, "get_firebase_app"), \
                 self.assertRaises(AuthenticationError):
                auth.verify_id_token("bad")
        with patch.object(auth.firebase_auth, "verify_id_token", return_value={
            "uid": "u", "email": "x@example.com", "email_verified": False,
        }), patch.object(auth, "get_firebase_app"), self.assertRaises(AuthenticationError):
            auth.verify_id_token("unverified")


class PermissionTest(unittest.TestCase):
    def test_teacher_page_defaults_to_class_management_and_hides_school_input(self):
        source = (Path(__file__).parent / "teacher.py").read_text(encoding="utf-8")
        self.assertIn(
            'menus = ["🏫 수업 운영", "🧩 실습 관리", "📊 학습 통계"]', source
        )
        self.assertIn('key="teacher_menu"', source)
        self.assertIn('actor["role"] in {"super_admin", "admin"}', source)
        self.assertIn('set_teacher_role(actor, email,', source)
        self.assertIn('조회 계정 {len(teachers)}명', source)
        self.assertIn("{' (나)' if is_me else ''}", source)
        self.assertIn('st.caption("🔒 권한 변경 불가")', source)
        self.assertIn('"admin": "공동 관리자"', source)
        self.assertIn('(actor["role"] == "admin" and is_me)', source)
        self.assertNotIn('st.text_input("학교 식별자"', source)

    def test_missing_admin_setting_fails_closed(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(auth, "get_setting", return_value=""), \
             patch.object(teacher_permissions, "admin_email", return_value=""), \
             patch.object(teacher_permissions, "_reference") as reference, \
             self.assertRaises(AuthenticationError):
            reference.return_value.get.return_value.exists = False
            teacher_permissions.authorize(Identity("u", "any@example.com"))

    def test_admin_and_active_teacher_are_distinct(self):
        with patch.object(teacher_permissions, "admin_email", return_value="admin@example.com"):
            self.assertEqual("super_admin", teacher_permissions.authorize(
                Identity("a", "admin@example.com"))["role"])
            snapshot = MagicMock(exists=True)
            snapshot.to_dict.return_value = {
                "email": "teacher@example.com", "active": True, "school_id": "school-a"
            }
            with patch.object(teacher_permissions, "_reference") as reference:
                reference.return_value.get.return_value = snapshot
                actor = teacher_permissions.authorize(Identity("t", "teacher@example.com"))
                self.assertEqual(("teacher", "school-a"), (actor["role"], actor["school_id"]))

    def test_only_exact_admin_role_grants_additional_admin(self):
        snapshot = MagicMock(exists=True)
        with patch.object(teacher_permissions, "admin_email", return_value="owner@example.com"), \
             patch.object(teacher_permissions, "_reference") as reference:
            reference.return_value.get.return_value = snapshot
            for stored_role, expected in ((None, "teacher"), ("owner", "teacher"),
                                          ("super_admin", "teacher"), ("admin", "admin")):
                snapshot.to_dict.return_value = {
                    "active": True, "school_id": "school-a", "role": stored_role,
                }
                actor = teacher_permissions.authorize(Identity("u", "teacher@example.com"))
                self.assertEqual(expected, actor["role"])

    def test_unapproved_and_disabled_teacher_are_rejected(self):
        with patch.object(teacher_permissions, "admin_email", return_value="admin@example.com"), \
             patch.object(teacher_permissions, "_reference") as reference:
            reference.return_value.get.return_value = MagicMock(exists=False)
            with self.assertRaises(AuthenticationError):
                teacher_permissions.authorize(Identity("u", "none@example.com"))
            disabled = MagicMock(exists=True)
            disabled.to_dict.return_value = {"active": False, "school_id": "s"}
            reference.return_value.get.return_value = disabled
            with self.assertRaises(AuthenticationError):
                teacher_permissions.authorize(Identity("u", "off@example.com"))

    def test_only_admin_can_manage_teachers_and_duplicates_are_blocked(self):
        teacher = {"role": "teacher", "email": "t@example.com"}
        with self.assertRaises(AuthenticationError):
            teacher_permissions.require_admin(teacher)
        with self.assertRaises(AuthenticationError):
            teacher_permissions.list_teachers(teacher)
        admin = {"role": "super_admin", "email": "admin@example.com", "uid": "admin"}
        with patch.object(teacher_permissions, "admin_email", return_value="admin@example.com"), \
             patch.object(teacher_permissions, "_reference") as reference:
            reference.return_value.get.return_value.exists = True
            with self.assertRaisesRegex(ValueError, "이미 등록"):
                teacher_permissions.add_teacher(admin, "new@example.com")

    def test_new_teacher_uses_existing_operational_school_without_changing_existing_teacher(self):
        existing = MagicMock()
        existing.to_dict.return_value = {"email": "old@example.com", "school_id": "school-a"}
        client = MagicMock()
        client.collection.return_value.stream.side_effect = [[existing], []]
        reference = MagicMock()
        reference.get.return_value.exists = False
        admin = {"role": "super_admin", "email": "admin@example.com", "uid": "admin"}
        with patch.object(teacher_permissions, "admin_email", return_value="admin@example.com"), \
             patch.object(teacher_permissions, "get_firestore_client", return_value=client), \
             patch.object(teacher_permissions, "_reference", return_value=reference):
            teacher_permissions.add_teacher(admin, "new@example.com")
        self.assertEqual("school-a", reference.create.call_args.args[0]["school_id"])

    def test_ambiguous_operational_schools_block_registration(self):
        first, second = MagicMock(), MagicMock()
        first.to_dict.return_value = {"school_id": "school-a"}
        second.to_dict.return_value = {"school_id": "school-b"}
        client = MagicMock()
        client.collection.return_value.stream.side_effect = [[first], [second]]
        reference = MagicMock()
        reference.get.return_value.exists = False
        admin = {"role": "super_admin", "email": "admin@example.com", "uid": "admin"}
        with patch.object(teacher_permissions, "admin_email", return_value="admin@example.com"), \
             patch.object(teacher_permissions, "get_firestore_client", return_value=client), \
             patch.object(teacher_permissions, "_reference", return_value=reference), \
             self.assertRaisesRegex(ValueError, "여러 개"):
            teacher_permissions.add_teacher(admin, "new@example.com")
        reference.create.assert_not_called()

    def test_fresh_install_uses_stable_default_school(self):
        client = MagicMock()
        client.collection.return_value.stream.return_value = []
        reference = MagicMock()
        reference.get.return_value.exists = False
        admin = {"role": "super_admin", "email": "admin@example.com", "uid": "admin"}
        with patch.object(teacher_permissions, "admin_email", return_value="admin@example.com"), \
             patch.object(teacher_permissions, "get_firestore_client", return_value=client), \
             patch.object(teacher_permissions, "_reference", return_value=reference):
            teacher_permissions.add_teacher(admin, "new@example.com")
        self.assertEqual("default", reference.create.call_args.args[0]["school_id"])

    def test_legacy_data_without_school_uses_stable_default(self):
        legacy = MagicMock()
        legacy.to_dict.return_value = {"id": 1, "school_id": None}
        client = MagicMock()
        permissions, practices = MagicMock(), MagicMock()
        permissions.stream.return_value = []
        practices.stream.return_value = [legacy]
        client.collection.side_effect = lambda name: (
            permissions if name == teacher_permissions.COLLECTION else practices
        )
        reference = MagicMock()
        reference.get.return_value.exists = False
        admin = {"role": "super_admin", "email": "admin@example.com", "uid": "admin"}
        with patch.object(teacher_permissions, "admin_email", return_value="admin@example.com"), \
             patch.object(teacher_permissions, "get_firestore_client", return_value=client), \
             patch.object(teacher_permissions, "_reference", return_value=reference):
            teacher_permissions.add_teacher(admin, "new@example.com")
        self.assertEqual("default", reference.create.call_args.args[0]["school_id"])

    def test_admin_can_list_firestore_teacher_fields(self):
        snapshot = MagicMock(id="teacher-document")
        snapshot.to_dict.return_value = {
            "email": "teacher@example.com", "school_id": "school-a", "active": True,
        }
        client = MagicMock()
        client.collection.return_value.stream.return_value = [snapshot]
        admin = {"role": "super_admin", "email": "admin@example.com", "uid": "admin"}
        with patch.object(teacher_permissions, "admin_email", return_value="admin@example.com"), \
             patch.object(teacher_permissions, "get_firestore_client", return_value=client):
            teachers = teacher_permissions.list_teachers(admin)
        self.assertEqual(
            [("admin@example.com", "super_admin", True),
             ("teacher@example.com", "teacher", True)],
            [(item["email"], item["role"], item["active"]) for item in teachers],
        )
        self.assertEqual(
            {"id", "email", "role", "active"}, set(teachers[1])
        )

    def test_super_admin_can_grant_and_revoke_additional_admin(self):
        reference = MagicMock()
        reference.get.return_value = MagicMock(exists=True, to_dict=lambda: {
            "email": "teacher@example.com", "school_id": "school-a", "role": "teacher",
        })
        client = MagicMock()
        owner = {"role": "super_admin", "email": "admin@example.com", "uid": "owner"}
        with patch.object(teacher_permissions, "admin_email", return_value="admin@example.com"), \
             patch.object(teacher_permissions, "get_firestore_client", return_value=client), \
             patch.object(teacher_permissions, "_reference", return_value=reference), \
             patch.object(teacher_permissions.firestore, "transactional", lambda function: function):
            teacher_permissions.set_teacher_role(owner, "teacher@example.com", "admin")
            teacher_permissions.set_teacher_role(owner, "teacher@example.com", "teacher")
        updates = client.transaction.return_value.update.call_args_list
        self.assertEqual("admin", updates[0].args[1]["role"])
        self.assertEqual("teacher", updates[1].args[1]["role"])

    def test_additional_admin_manages_only_same_school_regular_teachers(self):
        manager = {"role": "admin", "email": "manager@example.com", "uid": "manager",
                   "school_id": "school-a", "active": True}
        same = MagicMock(id="same")
        same.to_dict.return_value = {
            "email": "same@example.com", "school_id": "school-a", "active": True,
        }
        other = MagicMock(id="other")
        other.to_dict.return_value = {
            "email": "other@example.com", "school_id": "school-b", "active": True,
        }
        peer = MagicMock(id="peer")
        peer.to_dict.return_value = {
            "email": "peer@example.com", "school_id": "school-a", "role": "admin", "active": True,
        }
        self_account = MagicMock(id="manager")
        self_account.to_dict.return_value = {
            "email": "manager@example.com", "school_id": "school-a", "role": "admin", "active": True,
        }
        inactive = MagicMock(id="inactive")
        inactive.to_dict.return_value = {
            "email": "inactive@example.com", "school_id": "school-a", "active": False,
        }
        duplicate_owner = MagicMock(id="owner")
        duplicate_owner.to_dict.return_value = {
            "email": "admin@example.com", "school_id": "school-a", "role": "admin", "active": True,
        }
        client = MagicMock()
        client.collection.return_value.stream.return_value = [
            same, other, peer, self_account, inactive, duplicate_owner,
        ]
        new_reference = MagicMock()
        new_reference.get.return_value.exists = False
        with patch.object(teacher_permissions, "admin_email", return_value="admin@example.com"), \
             patch.object(teacher_permissions, "authorize", return_value=manager), \
             patch.object(teacher_permissions, "get_firestore_client", return_value=client), \
             patch.object(teacher_permissions, "_reference", return_value=new_reference):
            accounts = teacher_permissions.list_teachers(manager)
            self.assertEqual([
                "admin@example.com", "manager@example.com", "peer@example.com",
                "inactive@example.com", "same@example.com",
            ], [
                item["email"] for item in accounts
            ])
            self.assertEqual(
                {"super_admin": 1, "admin": 2, "teacher": 2},
                {role: sum(item["role"] == role for item in accounts)
                 for role in ("super_admin", "admin", "teacher")},
            )
            self.assertFalse(next(item for item in accounts
                                  if item["email"] == "inactive@example.com")["active"])
            teacher_permissions.add_teacher(manager, "new@example.com")
        created = new_reference.create.call_args.args[0]
        self.assertEqual(("school-a", "teacher"), (created["school_id"], created["role"]))

    def test_co_admin_manages_other_admin_but_not_self_or_other_school(self):
        manager = {"role": "admin", "email": "manager@example.com", "uid": "manager",
                   "school_id": "school-a", "active": True}
        actor_reference, target_reference = MagicMock(), MagicMock()
        actor_reference.get.return_value = MagicMock(exists=True, to_dict=lambda: {
            "email": manager["email"], "school_id": "school-a", "role": "admin", "active": True,
        })
        target_data = {
            "email": "peer@example.com", "school_id": "school-a", "role": "admin", "active": True,
        }
        target_reference.get.return_value = MagicMock(
            exists=True, to_dict=lambda: target_data,
        )
        client = MagicMock()

        def reference(email):
            return actor_reference if email == manager["email"] else target_reference

        with patch.object(teacher_permissions, "authorize", return_value=manager), \
             patch.object(teacher_permissions, "get_firestore_client", return_value=client), \
             patch.object(teacher_permissions, "_reference", side_effect=reference), \
             patch.object(teacher_permissions.firestore, "transactional", lambda function: function):
            teacher_permissions.set_teacher_role(manager, "peer@example.com", "teacher")
            teacher_permissions.set_teacher_active(manager, "peer@example.com", False)
            teacher_permissions.delete_teacher(manager, "peer@example.com")
            with self.assertRaises(ValueError):
                teacher_permissions.set_teacher_role(manager, manager["email"], "teacher")
            target_data["school_id"] = "school-b"
            with self.assertRaises(AuthenticationError):
                teacher_permissions.delete_teacher(manager, "other@example.com")

        transaction = client.transaction.return_value
        self.assertEqual("teacher", transaction.update.call_args_list[0].args[1]["role"])
        self.assertFalse(transaction.update.call_args_list[1].args[1]["active"])
        transaction.delete.assert_called_once_with(target_reference)

    def test_co_admin_cannot_create_or_modify_super_admin(self):
        manager = {"role": "admin", "email": "manager@example.com", "uid": "manager",
                   "school_id": "school-a", "active": True}
        with patch.object(teacher_permissions, "authorize", return_value=manager), \
             patch.object(teacher_permissions, "admin_email", return_value="owner@example.com"):
            with self.assertRaises(ValueError):
                teacher_permissions.set_teacher_role(manager, "teacher@example.com", "super_admin")
            with self.assertRaises(ValueError):
                teacher_permissions.set_teacher_role(manager, "owner@example.com", "teacher")
            with self.assertRaises(ValueError):
                teacher_permissions.delete_teacher(manager, "owner@example.com")


class SecureDatabaseTest(unittest.TestCase):
    def setUp(self):
        secure_database.set_actor({"role": "teacher", "email": "t@example.com",
                                   "uid": "u", "school_id": "school-a", "active": True})

    def test_school_isolation_and_revocation_recheck(self):
        actor = {"role": "teacher", "email": "t@example.com", "uid": "u",
                 "school_id": "school-a", "active": True}
        with patch.object(secure_database, "authorize", return_value=actor), \
             patch.object(secure_database._database, "list_practices", return_value=[
                 {"id": 1, "school_id": "school-a"}, {"id": 2, "school_id": "school-b"},
                 {"id": 3, "school_id": None},
             ]):
            self.assertEqual([1], [item["id"] for item in secure_database.list_practices()])
        with patch.object(secure_database, "authorize", return_value=actor), \
             patch.object(secure_database._database, "get_practice", return_value={
                 "id": 2, "school_id": "school-b"
             }), patch.object(secure_database._database, "get_question_answers") as records, \
             self.assertRaises(AuthenticationError):
            secure_database.get_question_answers(2, "2026-11-01", "2026-11-30")
        records.assert_not_called()
        with patch.object(secure_database, "authorize", side_effect=AuthenticationError("revoked")), \
             self.assertRaises(AuthenticationError):
            secure_database.list_practices()

    def test_new_practice_uses_teacher_or_admin_operational_school(self):
        teacher = {"role": "teacher", "email": "t@example.com", "uid": "u",
                   "school_id": "school-a", "active": True}
        with patch.object(secure_database, "authorize", return_value=teacher), \
             patch.object(secure_database._database, "create_practice", return_value=1) as create:
            secure_database.create_practice("실습")
        self.assertEqual("school-a", create.call_args.args[2])

        admin = {"role": "super_admin", "email": "admin@example.com", "uid": "a",
                 "school_id": None, "active": True}
        with patch.object(secure_database, "authorize", return_value=admin), \
             patch.object(secure_database, "operational_school_id", return_value="default"), \
             patch.object(secure_database._database, "create_practice", return_value=2) as create:
            secure_database.create_practice("관리자 실습")
        self.assertEqual("default", create.call_args.args[2])

    def test_logout_state_blocks_protected_calls(self):
        secure_database.set_actor(None)
        with self.assertRaises(AuthenticationError):
            secure_database.list_practices()

    def test_review_and_guidance_writes_recheck_school_and_actor(self):
        actor = {"role": "teacher", "email": "t@example.com", "uid": "u",
                 "school_id": "school-a", "active": True}
        with patch.object(secure_database, "authorize", return_value=actor), \
             patch.object(secure_database._database, "get_practice", return_value={
                 "id": 2, "school_id": "school-b"
             }), patch.object(secure_database._database, "save_question_review") as save, \
             self.assertRaises(AuthenticationError):
            secure_database.save_question_review(2, "event", "", "reviewed", False,
                                                 "practice", None, None)
        save.assert_not_called()
        with patch.object(secure_database, "authorize", return_value=actor), \
             patch.object(secure_database._database, "get_practice", return_value={
                 "id": 1, "school_id": "school-a"
             }), patch.object(secure_database._database, "save_guidance_instruction",
                              return_value=("g", 1)) as save:
            secure_database.save_guidance_instruction(
                1, None, "지침", "practice", None, None, True, expected_version=None
            )
        self.assertEqual("u", save.call_args.kwargs["actor"]["uid"])

    def test_only_admin_can_change_student_ai_service(self):
        teacher = {"role": "teacher", "email": "t@example.com", "uid": "u",
                   "school_id": "school-a", "active": True}
        with patch.object(secure_database, "authorize", return_value=teacher), \
             patch.object(secure_database._database, "set_ai_service_enabled") as change, \
             self.assertRaises(AuthenticationError):
            secure_database.set_ai_service_enabled(False)
        change.assert_not_called()
        admin = {"role": "super_admin", "email": "a@example.com", "uid": "admin",
                 "school_id": None, "active": True}
        with patch.object(secure_database, "authorize", return_value=admin), \
             patch.object(secure_database._database, "set_ai_service_enabled",
                          return_value=False) as change:
            self.assertFalse(secure_database.set_ai_service_enabled(False))
        self.assertEqual("admin", change.call_args.args[1]["uid"])

        additional_admin = {"role": "admin", "email": "manager@example.com", "uid": "manager",
                            "school_id": "school-a", "active": True}
        with patch.object(secure_database, "authorize", return_value=additional_admin), \
             patch.object(secure_database._database, "set_ai_service_enabled",
                          return_value=True) as change:
            self.assertTrue(secure_database.set_ai_service_enabled(True))
        self.assertEqual("manager", change.call_args.args[1]["uid"])

    def test_revoked_additional_admin_is_rechecked_on_next_request(self):
        downgraded = {"role": "teacher", "email": "manager@example.com", "uid": "manager",
                      "school_id": "school-a", "active": True}
        with patch.object(secure_database, "authorize", return_value=downgraded), \
             patch.object(secure_database._database, "get_ai_service_status") as status, \
             self.assertRaises(AuthenticationError):
            secure_database.get_ai_service_status("2026-11-30")
        status.assert_not_called()


if __name__ == "__main__":
    unittest.main()
